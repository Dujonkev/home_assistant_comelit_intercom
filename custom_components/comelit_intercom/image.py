"""Image entity holding the latest captured visitor snapshot per camera."""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import logging
from typing import TYPE_CHECKING, Any

from homeassistant.components.image import ImageEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .api import ComelitAuthError, ComelitError, Endpoint
from .const import CONF_SNAPSHOT_ON_RING, DOMAIN, SNAPSHOT_TIMEOUT
from .entity import ComelitEntity

if TYPE_CHECKING:
    from . import ComelitConfigEntry

PARALLEL_UPDATES = 0
STORAGE_VERSION = 1
SAVE_DELAY = 2
_LOGGER = logging.getLogger(__name__)


def last_visitor_key(entry_id: str, endpoint_id: str) -> str:
    """Return a filesystem-safe storage key for an endpoint's last visitor snapshot."""
    digest = hashlib.sha256(endpoint_id.encode("utf-8")).hexdigest()[:16]
    return f"{DOMAIN}.{entry_id}.last_visitor.{digest}"


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ComelitConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities(
        ComelitLastVisitorImage(hass, entry, endpoint)
        for endpoint in entry.runtime_data.endpoints
        if endpoint.camera and endpoint.id in entry.runtime_data.videos
    )


class ComelitLastVisitorImage(ComelitEntity, ImageEntity):
    """Latest JPEG snapshot captured by comelit_intercom.snapshot or on doorbell ring."""

    _attr_translation_key = "last_visitor"
    _attr_content_type = "image/jpeg"

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ComelitConfigEntry,
        endpoint: Endpoint,
    ) -> None:
        ImageEntity.__init__(self, hass)
        ComelitEntity.__init__(self, entry, endpoint)
        self.hass = hass
        self._attr_unique_id = f"{entry.unique_id}_{endpoint.id}_last_visitor"
        self._attr_entity_registry_enabled_default = "CAMERA" in endpoint.categories
        self.video = entry.runtime_data.videos[endpoint.id]
        self._cached_image: bytes | None = None
        self._capture_task: asyncio.Task[None] | None = None
        self._dirty = False
        self._store: Store[dict[str, str]] = Store(
            hass, STORAGE_VERSION, last_visitor_key(entry.entry_id, endpoint.id)
        )

    def _serialize_snapshot(self) -> dict[str, str]:
        self._dirty = False
        if self._cached_image is None or self._attr_image_last_updated is None:
            return {}
        return {
            "updated": self._attr_image_last_updated.isoformat(),
            "image_b64": base64.b64encode(self._cached_image).decode("ascii"),
        }

    @callback
    def _handle_snapshot(self, image: bytes) -> None:
        self._cached_image = image
        self._attr_image_last_updated = dt_util.utcnow()
        self._dirty = True
        self._store.async_delay_save(self._serialize_snapshot, SAVE_DELAY)
        self.async_write_ha_state()

    @callback
    def _handle_ring(self, _details: dict[str, Any]) -> None:
        if self._capture_task is not None and not self._capture_task.done():
            return
        self._capture_task = self.hass.async_create_task(self._capture_on_ring())

    async def _capture_on_ring(self) -> None:
        try:
            async with asyncio.timeout(SNAPSHOT_TIMEOUT):
                image = await self.video.image()
        except ComelitAuthError:
            self.start_reauth()
            _LOGGER.warning(
                "Comelit last-visitor snapshot auth failed for %s",
                self.endpoint.name,
            )
        except (ComelitError, TimeoutError) as err:
            _LOGGER.warning(
                "Comelit last-visitor snapshot failed for %s: %s",
                self.endpoint.name,
                str(err) or "video did not start in time",
            )
        else:
            self._handle_snapshot(image)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        stored = await self._store.async_load()
        if (
            self._cached_image is None
            and isinstance(stored, dict)
            and isinstance(stored.get("image_b64"), str)
        ):
            try:
                raw = base64.b64decode(stored["image_b64"], validate=True)
            except (binascii.Error, ValueError):
                _LOGGER.debug("Ignoring corrupt cached Comelit snapshot")
            else:
                if raw:
                    self._cached_image = raw
                    updated = stored.get("updated")
                    parsed = (
                        dt_util.parse_datetime(updated)
                        if isinstance(updated, str)
                        else None
                    )
                    self._attr_image_last_updated = parsed or dt_util.utcnow()
                    self.async_write_ha_state()
        self.async_on_remove(
            self.entry.runtime_data.add_snapshot_listener(
                self.endpoint.id, self._handle_snapshot
            )
        )
        if self.entry.options.get(CONF_SNAPSHOT_ON_RING, False):
            self.async_on_remove(
                self.entry.runtime_data.add_ring_listener(self._handle_ring)
            )

    async def async_will_remove_from_hass(self) -> None:
        if self._capture_task is not None and not self._capture_task.done():
            self._capture_task.cancel()
            await asyncio.gather(self._capture_task, return_exceptions=True)
            self._capture_task = None
        if self._dirty and self._cached_image is not None:
            await self._store.async_save(self._serialize_snapshot())
        await super().async_will_remove_from_hass()

    async def async_image(self) -> bytes | None:
        return self._cached_image
