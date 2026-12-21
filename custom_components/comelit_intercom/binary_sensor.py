"""Diagnostic view of the on-demand video connection of each camera."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import Endpoint
from .entity import ComelitEntity

if TYPE_CHECKING:
    from . import ComelitConfigEntry

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ComelitConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities(
        ComelitVideoSensor(entry, endpoint)
        for endpoint in entry.runtime_data.endpoints
        if endpoint.camera and endpoint.id in entry.runtime_data.videos
    )


class ComelitVideoSensor(ComelitEntity, BinarySensorEntity):
    """On while the monitor delivers video. Push-updated from local state only."""

    _attr_translation_key = "video"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_should_poll = False
    _unrecorded_attributes = frozenset({"frames_in_session", "last_image_at"})

    def __init__(self, entry: ComelitConfigEntry, endpoint: Endpoint) -> None:
        super().__init__(entry, endpoint)
        self._attr_unique_id = f"{entry.unique_id}_{endpoint.id}_video"
        self._attr_entity_registry_enabled_default = "CAMERA" in endpoint.categories
        self.video = entry.runtime_data.videos[endpoint.id]
        self._refresh_state()

    def _refresh_state(self) -> None:
        status = self.video.status()
        self._attr_is_on = status["connected"]
        self._attr_extra_state_attributes = {
            key: value for key, value in status.items() if key != "connected"
        }

    @callback
    def _handle_status_change(self) -> None:
        self._refresh_state()
        self.async_write_ha_state()

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self._refresh_state()
        self.async_on_remove(self.video.add_status_listener(self._handle_status_change))

    async def async_update(self) -> None:
        self._refresh_state()
