"""Doorbell events from the Comelit app's call notification on a phone.

The Comelit cloud advertises DoorbellEventSource endpoints but only pushes ring
events to the official app (Firebase) and to voice assistants; it offers no
endpoint to read them. The Home Assistant companion app can report the phone's
last notification, so a Comelit call notification becomes a "ring" event here.
"""

from __future__ import annotations

import logging
import time

from homeassistant.components.event import EventDeviceClass, EventEntity
from homeassistant.core import Event, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.event import async_track_state_change_event

from .const import (
    CONF_NOTIFY_PACKAGE,
    CONF_NOTIFY_SENSORS,
    DEFAULT_NOTIFY_PACKAGE,
    DOMAIN,
    RING_DEBOUNCE,
)

_LOGGER = logging.getLogger(__name__)
PARALLEL_UPDATES = 0
REMOVED_SUFFIX = ("_last_notification", "_last_removed_notification")
# Android categories that are never a call: the Comelit app keeps a permanent
# "Comelit Service is running" notification in the "service" category.
IGNORED_CATEGORIES = {"service", "progress", "status", "sys", "transport", "promo"}


async def async_setup_entry(hass, entry, async_add_entities):
    if any(endpoint.doorbell for endpoint in entry.runtime_data.endpoints):
        async_add_entities([ComelitRingEvent(entry)])


def removed_sensor(entity_id: str) -> str | None:
    """Companion app pairs last_notification with last_removed_notification."""
    posted, removed = REMOVED_SUFFIX
    if entity_id.endswith(posted):
        return entity_id[: -len(posted)] + removed
    return None


class ComelitRingEvent(EventEntity):
    _attr_has_entity_name = True
    _attr_translation_key = "ring"
    _attr_device_class = EventDeviceClass.DOORBELL
    _attr_should_poll = False

    def __init__(self, entry):
        self.entry = entry
        self._attr_event_types = ["ring", "call_ended"]
        self._attr_unique_id = f"{entry.unique_id}_ring"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{entry.unique_id}_account")},
            name="Interphone Comelit",
            manufacturer="Comelit",
            model="ViP account",
        )
        options = entry.options
        self._posted = list(options.get(CONF_NOTIFY_SENSORS, []))
        self._removed = [r for s in self._posted if (r := removed_sensor(s))]
        self._package = (
            options.get(CONF_NOTIFY_PACKAGE) or DEFAULT_NOTIFY_PACKAGE
        ).strip()
        self._last_ring = 0.0
        self._ringing = False
        self._doorbells = [e.name for e in entry.runtime_data.endpoints if e.doorbell]

    @property
    def available(self) -> bool:
        # Without a phone sensor there is no source: say so instead of idling.
        return bool(self._posted)

    async def async_added_to_hass(self) -> None:
        if not self._posted:
            return
        self.async_on_remove(
            async_track_state_change_event(
                self.hass, self._posted + self._removed, self._handle
            )
        )

    def _from_comelit(self, attributes) -> bool:
        package = str(attributes.get("package") or "")
        if not (self._package and package.startswith(self._package)):
            return False
        category = str(attributes.get("category") or "").lower()
        text = str(attributes.get("android.text") or "").lower()
        return category not in IGNORED_CATEGORIES and "service is running" not in text

    @callback
    def _handle(self, event: Event) -> None:
        new = event.data.get("new_state")
        if new is None or new.state in ("unknown", "unavailable"):
            return
        attributes = new.attributes
        if not self._from_comelit(attributes):
            return
        title = attributes.get("android.title") or attributes.get("title")
        text = attributes.get("android.text") or new.state
        details = {
            "title": title,
            "text": text,
            "phone": new.entity_id,
            "doorbell": next(
                (
                    name
                    for name in self._doorbells
                    if name and f"{title} {text}".lower().find(name.lower()) >= 0
                ),
                None,
            ),
        }
        if event.data["entity_id"] in self._removed:
            if not self._ringing:
                return
            self._ringing = False
            self._trigger_event("call_ended", details)
        else:
            now = time.monotonic()
            if self._ringing and now - self._last_ring < RING_DEBOUNCE:
                return
            self._ringing, self._last_ring = True, now
            _LOGGER.debug("Comelit ring detected on %s", new.entity_id)
            self._trigger_event("ring", details)
        self.async_write_ha_state()
