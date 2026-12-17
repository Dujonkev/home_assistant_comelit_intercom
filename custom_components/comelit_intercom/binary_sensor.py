"""Diagnostic view of the on-demand video connection of each camera."""

from datetime import timedelta

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory

from .entity import ComelitEntity

PARALLEL_UPDATES = 0
SCAN_INTERVAL = timedelta(seconds=10)


async def async_setup_entry(hass, entry, async_add_entities):
    async_add_entities(
        ComelitVideoSensor(entry, endpoint)
        for endpoint in entry.runtime_data.endpoints
        if endpoint.camera and endpoint.id in entry.runtime_data.videos
    )


class ComelitVideoSensor(ComelitEntity, BinarySensorEntity):
    """On while the monitor delivers video. Reads local state only, no cloud call."""

    _attr_translation_key = "video"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_should_poll = True

    def __init__(self, entry, endpoint):
        super().__init__(entry, endpoint)
        self._attr_unique_id = f"{entry.unique_id}_{endpoint.id}_video"
        self._attr_entity_registry_enabled_default = "CAMERA" in endpoint.categories
        self.video = entry.runtime_data.videos[endpoint.id]

    async def async_update(self) -> None:
        status = self.video.status()
        self._attr_is_on = status["connected"]
        self._attr_extra_state_attributes = {
            key: value for key, value in status.items() if key != "connected"
        }
