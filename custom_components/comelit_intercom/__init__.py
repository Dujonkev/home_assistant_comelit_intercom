"""Home Assistant support for Comelit cloud-signalled ViP intercoms."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import probatio as vol
from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import (
    CONF_EMAIL,
    CONF_PASSWORD,
    EVENT_HOMEASSISTANT_STOP,
    Platform,
)
from homeassistant.core import Event, HomeAssistant, ServiceCall
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    ConfigEntryNotReady,
    HomeAssistantError,
    ServiceValidationError,
)
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import service
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.importlib import async_import_module
from homeassistant.helpers.storage import Store

from .api import ComelitAuthError, ComelitClient, ComelitError, Endpoint
from .const import CONF_RESOLUTION, DEFAULT_RESOLUTION, DISCOVERY_TIMEOUT, DOMAIN
from .frontend import async_register_card
from .image import last_visitor_key
from .journal import RingJournal, journal_key

if TYPE_CHECKING:
    from .event import ComelitRingEvent
    from .media import VideoManager

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CAMERA,
    Platform.EVENT,
    Platform.IMAGE,
    Platform.LOCK,
    Platform.SENSOR,
]
STORAGE_VERSION = 1


def endpoints_to_data(endpoints: list[Endpoint]) -> list[dict[str, Any]]:
    return [
        {
            "id": e.id,
            "name": e.name,
            "capabilities": list(e.capabilities),
            "categories": list(e.categories),
        }
        for e in endpoints
    ]


def endpoints_from_data(data: list[dict[str, Any]] | None) -> list[Endpoint]:
    return [
        Endpoint(
            d["id"],
            d["name"],
            tuple(d.get("capabilities", ())),
            tuple(d.get("categories", ())),
        )
        for d in data or []
        if isinstance(d, dict) and "id" in d and "name" in d
    ]


CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


@dataclass
class ComelitData:
    """Data owned by one config entry."""

    client: ComelitClient
    endpoints: list[Endpoint]
    videos: dict[str, VideoManager] = field(default_factory=dict)
    ring_event: ComelitRingEvent | None = None
    journal: RingJournal | None = None
    _snapshot_listeners: dict[str, set[Callable[[bytes], None]]] = field(
        default_factory=dict, repr=False
    )
    _ring_listeners: set[Callable[[dict[str, Any]], None]] = field(
        default_factory=set, repr=False
    )

    def add_snapshot_listener(
        self, endpoint_id: str, listener: Callable[[bytes], None]
    ) -> Callable[[], None]:
        """Subscribe to new JPEG snapshots captured for an endpoint."""
        listeners = self._snapshot_listeners.setdefault(endpoint_id, set())
        listeners.add(listener)

        def remove() -> None:
            listeners.discard(listener)
            if not listeners:
                self._snapshot_listeners.pop(endpoint_id, None)

        return remove

    def notify_snapshot(self, endpoint_id: str, image: bytes) -> None:
        """Notify listeners (e.g. Last Visitor image entity) of a fresh snapshot."""
        for listener in tuple(self._snapshot_listeners.get(endpoint_id, ())):
            try:
                listener(image)
            except Exception:
                _LOGGER.debug("Snapshot listener failed", exc_info=True)

    def add_ring_listener(
        self, listener: Callable[[dict[str, Any]], None]
    ) -> Callable[[], None]:
        """Subscribe to doorbell ring events."""
        self._ring_listeners.add(listener)

        def remove() -> None:
            self._ring_listeners.discard(listener)

        return remove

    def notify_ring(self, details: dict[str, Any]) -> None:
        """Notify listeners that a doorbell ring event occurred."""
        for listener in tuple(self._ring_listeners):
            try:
                listener(details)
            except Exception:
                _LOGGER.debug("Ring listener failed", exc_info=True)

    async def close(self) -> None:
        await asyncio.gather(*(video.close() for video in self.videos.values()))


type ComelitConfigEntry = ConfigEntry[ComelitData]


def _loaded_entries(
    hass: HomeAssistant, entry_id: str | None = None
) -> list[ComelitConfigEntry]:
    entries = [
        entry
        for entry in hass.config_entries.async_entries(DOMAIN)
        if getattr(entry, "state", ConfigEntryState.LOADED) is ConfigEntryState.LOADED
        and getattr(entry, "runtime_data", None) is not None
    ]
    if entry_id is not None:
        return [entry for entry in entries if entry.entry_id == entry_id]
    return entries


async def _handle_trigger_ring(hass: HomeAssistant, call: ServiceCall) -> None:
    """Trigger the doorbell event entity natively (iOS Shortcuts, webhooks, etc.)."""
    entry_id: str | None = call.data.get("entry_id")
    entries = _loaded_entries(hass, entry_id)
    if entry_id is not None and not entries:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="entry_not_found",
        )
    ring_entities = [
        entry.runtime_data.ring_event
        for entry in entries
        if entry.runtime_data.ring_event is not None
    ]
    if not ring_entities:
        raise HomeAssistantError(
            translation_domain=DOMAIN,
            translation_key="no_ring_entity",
        )
    title: str = call.data.get("title", "Doorbell")
    text: str = call.data.get("text", "")
    doorbell: str | None = call.data.get("doorbell")
    source: str = call.data.get("source", "manual")
    for ring_entity in ring_entities:
        ring_entity.trigger_manual_ring(
            title=title,
            text=text,
            doorbell=doorbell,
            source=source,
        )


async def _handle_refresh_devices(hass: HomeAssistant, call: ServiceCall) -> None:
    """Re-run cloud discovery, update cached endpoints, and reload entry."""
    entry_id: str | None = call.data.get("entry_id")
    entries = _loaded_entries(hass, entry_id)
    if not entries:
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key="entry_not_found",
        )
    for entry in entries:
        try:
            async with asyncio.timeout(DISCOVERY_TIMEOUT):
                endpoints = await entry.runtime_data.client.discover()
            if not endpoints:
                raise ComelitError("Comelit cloud returned no devices")
        except ComelitAuthError as err:
            entry.async_start_reauth(hass)
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="auth_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        except (ComelitError, TimeoutError) as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="refresh_failed",
                translation_placeholders={
                    "error": str(err) or "Comelit cloud timed out"
                },
            ) from err
        store: Store[list[dict[str, Any]]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}.endpoints"
        )
        await store.async_save(endpoints_to_data(endpoints))
        await hass.config_entries.async_reload(entry.entry_id)


async def async_setup(hass: HomeAssistant, config: dict[str, Any]) -> bool:
    """Keep actions registered even when an account is temporarily unavailable."""
    await async_register_card(hass)
    service.async_register_platform_entity_service(
        hass,
        DOMAIN,
        "record",
        entity_domain=Platform.CAMERA,
        schema={
            vol.Required("filename"): cv.string,
            vol.Optional("duration", default=20): vol.All(
                vol.Coerce(int), vol.Range(min=1, max=300)
            ),
        },
        func="async_record",
    )
    service.async_register_platform_entity_service(
        hass,
        DOMAIN,
        "snapshot",
        entity_domain=Platform.CAMERA,
        schema={vol.Required("filename"): cv.string},
        func="async_snapshot",
    )

    async def trigger_ring_service(call: ServiceCall) -> None:
        await _handle_trigger_ring(hass, call)

    async def refresh_devices_service(call: ServiceCall) -> None:
        await _handle_refresh_devices(hass, call)

    hass.services.async_register(
        DOMAIN,
        "trigger_ring",
        trigger_ring_service,
        schema=vol.Schema(
            {
                vol.Optional("entry_id"): cv.string,
                vol.Optional("title", default="Doorbell"): cv.string,
                vol.Optional("text", default=""): cv.string,
                vol.Optional("doorbell"): cv.string,
                vol.Optional("source", default="manual"): cv.string,
            }
        ),
    )
    hass.services.async_register(
        DOMAIN,
        "refresh_devices",
        refresh_devices_service,
        schema=vol.Schema({vol.Optional("entry_id"): cv.string}),
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ComelitConfigEntry) -> bool:
    client = ComelitClient(
        async_get_clientsession(hass), entry.data[CONF_EMAIL], entry.data[CONF_PASSWORD]
    )
    store: Store[list[dict[str, Any]]] = Store(
        hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}.endpoints"
    )
    try:
        async with asyncio.timeout(DISCOVERY_TIMEOUT):
            endpoints = await client.discover()
        if not endpoints:
            # The cloud sometimes answers an empty list for an account that has
            # devices. Never let that wipe the cache or the entities.
            raise ComelitError("Comelit cloud returned no devices")
    except ComelitAuthError as err:
        raise ConfigEntryAuthFailed(str(err)) from err
    except (ComelitError, TimeoutError) as err:
        # The Comelit cloud is sometimes slow or down at startup. Reuse the last
        # known devices so the entities exist; video connects on demand later.
        endpoints = endpoints_from_data(await store.async_load())
        if not endpoints:
            raise ConfigEntryNotReady(str(err) or "Comelit cloud timed out") from err
        _LOGGER.warning(
            "Comelit cloud unavailable at startup (%s); using %d cached devices",
            str(err) or "timeout",
            len(endpoints),
        )
    else:
        await store.async_save(endpoints_to_data(endpoints))
    # Entry removal and config-flow imports must work even when the video
    # dependency could not be installed. Load it only during actual setup.
    try:
        media = await async_import_module(hass, f"{__package__}.media")
    except ImportError as err:
        raise ConfigEntryNotReady(
            "The Comelit video dependency could not be loaded. Check the installation logs."
        ) from err
    resolution = entry.options.get(CONF_RESOLUTION, DEFAULT_RESOLUTION)
    entry.runtime_data = ComelitData(
        client,
        endpoints,
        {
            endpoint.id: media.VideoManager(client, endpoint.id, resolution)
            for endpoint in endpoints
            if endpoint.camera
        },
    )
    journal = RingJournal(hass, entry.entry_id)
    await journal.async_load()
    entry.runtime_data.journal = journal
    entry.runtime_data.add_ring_listener(journal.add)
    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except BaseException:
        await entry.runtime_data.close()
        raise

    async def stop(event: Event) -> None:
        await entry.runtime_data.close()

    entry.async_on_unload(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, stop))
    entry.async_on_unload(entry.add_update_listener(_reload))
    return True


async def _reload(hass: HomeAssistant, entry: ComelitConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ComelitConfigEntry) -> bool:
    if unloaded := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        await entry.runtime_data.close()
        if entry.runtime_data.journal is not None:
            await entry.runtime_data.journal.async_flush()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: ComelitConfigEntry) -> None:
    """Remove persisted endpoint cache when the config entry is deleted."""
    store: Store[list[dict[str, Any]]] = Store(
        hass, STORAGE_VERSION, f"{DOMAIN}.{entry.entry_id}.endpoints"
    )
    cached_endpoints = endpoints_from_data(await store.async_load())
    await store.async_remove()
    await Store(hass, STORAGE_VERSION, journal_key(entry.entry_id)).async_remove()
    for endpoint in cached_endpoints:
        if endpoint.camera:
            await Store(
                hass, STORAGE_VERSION, last_visitor_key(entry.entry_id, endpoint.id)
            ).async_remove()


async def async_remove_config_entry_device(
    hass: HomeAssistant,
    config_entry: ComelitConfigEntry,
    device_entry: dr.DeviceEntry,
) -> bool:
    """Allow deleting stale devices that are no longer reported by Comelit."""
    active_ids = {
        (DOMAIN, endpoint.id) for endpoint in config_entry.runtime_data.endpoints
    }
    if any(endpoint.doorbell for endpoint in config_entry.runtime_data.endpoints):
        active_ids.add((DOMAIN, f"{config_entry.unique_id}_account"))
    return not bool(device_entry.identifiers & active_ids)
