"""Doorbell events from the Comelit app's call notification on a phone.

The Comelit cloud advertises DoorbellEventSource endpoints but only pushes ring
events to the official app (Firebase) and to voice assistants; it offers no
endpoint to read them. The Home Assistant companion app can report the phone's
last notification, so a Comelit call notification becomes a "ring" event here.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from homeassistant.components.event import EventDeviceClass, EventEntity
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_state_change_event

from .const import (
    CONF_IGNORED_KEYWORDS,
    CONF_NOTIFY_PACKAGE,
    CONF_NOTIFY_SENSORS,
    DEFAULT_IGNORED_KEYWORDS,
    DEFAULT_NOTIFY_PACKAGE,
    DOMAIN,
    RING_DEBOUNCE,
)

if TYPE_CHECKING:
    from . import ComelitConfigEntry

_LOGGER = logging.getLogger(__name__)
PARALLEL_UPDATES = 0
REMOVED_SUFFIX = ("_last_notification", "_last_removed_notification")
# Android categories that are never a call: the Comelit app keeps a permanent
# "Comelit Service is running" notification in the "service" category.
IGNORED_CATEGORIES = {"service", "progress", "status", "sys", "transport", "promo"}


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ComelitConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    if any(endpoint.doorbell for endpoint in entry.runtime_data.endpoints):
        async_add_entities([ComelitRingEvent(entry)])


def removed_sensor(entity_id: str) -> str | None:
    """Companion app pairs last_notification with last_removed_notification."""
    posted, removed = REMOVED_SUFFIX
    if entity_id.endswith(posted):
        return entity_id[: -len(posted)] + removed
    return None


def _parse_ignored_keywords(raw: Any) -> tuple[str, ...]:
    if raw is None:
        return DEFAULT_IGNORED_KEYWORDS
    if isinstance(raw, str):
        items = raw.split(",")
    else:
        items = list(raw)
    return tuple(keyword.strip().lower() for keyword in items if str(keyword).strip())


class ComelitRingEvent(EventEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "ring"
    _attr_device_class = EventDeviceClass.DOORBELL
    _attr_should_poll = False

    def __init__(self, entry: ComelitConfigEntry) -> None:
        self.entry = entry
        self._attr_event_types = ["ring", "call_ended"]
        self._attr_unique_id = f"{entry.unique_id}_ring"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{entry.unique_id}_account")},
            name="Comelit Intercom",
            manufacturer="Comelit",
            model="ViP account",
        )
        options = entry.options
        self._posted = list(options.get(CONF_NOTIFY_SENSORS, []))
        self._removed = [r for s in self._posted if (r := removed_sensor(s))]
        self._package = (
            options.get(CONF_NOTIFY_PACKAGE) or DEFAULT_NOTIFY_PACKAGE
        ).strip()
        self._ignored_keywords = _parse_ignored_keywords(
            options.get(CONF_IGNORED_KEYWORDS, DEFAULT_IGNORED_KEYWORDS)
        )
        self._last_ring: float | None = None
        self._ringing = False
        self._manual_triggered = False
        self._doorbells = [e.name for e in entry.runtime_data.endpoints if e.doorbell]

    @property
    def available(self) -> bool:
        # Without a phone sensor (or manual trigger) there is no source: say so
        # instead of idling silently.
        return bool(self._posted) or self._manual_triggered

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.entry.runtime_data.ring_event = self

        @callback
        def _unregister() -> None:
            if self.entry.runtime_data.ring_event is self:
                self.entry.runtime_data.ring_event = None

        self.async_on_remove(_unregister)
        if not self._posted:
            return
        self.async_on_remove(
            async_track_state_change_event(
                self.hass, self._posted + self._removed, self._handle
            )
        )

    def _from_comelit(self, attributes: Mapping[str, Any], state: str = "") -> bool:
        package = str(attributes.get("package") or "")
        if not (self._package and package.startswith(self._package)):
            return False
        category = str(attributes.get("category") or "").lower()
        if category in IGNORED_CATEGORIES:
            return False
        title = str(attributes.get("android.title") or attributes.get("title") or "")
        text = str(attributes.get("android.text") or "")
        haystack = f"{title} {text} {state}".lower()
        return not any(keyword in haystack for keyword in self._ignored_keywords)

    def _match_doorbell(self, title: Any, text: Any) -> str | None:
        haystack = f"{title or ''} {text or ''}".lower()
        return next(
            (name for name in self._doorbells if name and name.lower() in haystack),
            None,
        )

    @callback
    def trigger_manual_ring(
        self,
        *,
        title: str = "Doorbell",
        text: str = "",
        doorbell: str | None = None,
        source: str = "manual",
    ) -> None:
        """Emit a ring event from an external trigger (iOS Shortcut, webhook, etc.)."""
        self._manual_triggered = True
        self._ringing = True
        self._last_ring = time.monotonic()
        details: dict[str, Any] = {
            "title": title,
            "text": text,
            "phone": source,
            "doorbell": doorbell or self._match_doorbell(title, text),
        }
        _LOGGER.debug("Comelit manual ring triggered from %s", source)
        self._trigger_event("ring", details)
        self.async_write_ha_state()
        self.entry.runtime_data.notify_ring(details)

    @callback
    def _handle(self, event: Event) -> None:
        new = event.data.get("new_state")
        if new is None or new.state in ("unknown", "unavailable"):
            return
        attributes = new.attributes
        if not self._from_comelit(attributes, str(new.state)):
            return
        title = attributes.get("android.title") or attributes.get("title")
        text = attributes.get("android.text") or new.state
        details = {
            "title": title,
            "text": text,
            "phone": new.entity_id,
            "doorbell": self._match_doorbell(title, text),
        }
        if event.data["entity_id"] in self._removed:
            if not self._ringing:
                return
            self._ringing = False
            self._trigger_event("call_ended", details)
        else:
            now = time.monotonic()
            if self._last_ring is not None and now - self._last_ring < RING_DEBOUNCE:
                return
            self._ringing = True
            self._last_ring = now
            _LOGGER.debug("Comelit ring detected on %s", new.entity_id)
            self._trigger_event("ring", details)
            self.entry.runtime_data.notify_ring(details)
        self.async_write_ha_state()
