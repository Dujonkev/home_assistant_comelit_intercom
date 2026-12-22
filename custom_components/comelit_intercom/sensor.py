"""Doorbell ring history: last call and number of calls today."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_time_change
from homeassistant.util import dt as dt_util

from .const import DOMAIN

if TYPE_CHECKING:
    from . import ComelitConfigEntry

PARALLEL_UPDATES = 0
CALLS_IN_ATTRIBUTES = 20


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ComelitConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    if any(endpoint.doorbell for endpoint in entry.runtime_data.endpoints):
        async_add_entities(
            [ComelitLastCallSensor(entry), ComelitCallsTodaySensor(entry)]
        )


class _JournalSensor(SensorEntity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: ComelitConfigEntry, key: str) -> None:
        self.journal = entry.runtime_data.journal
        self._attr_translation_key = key
        self._attr_unique_id = f"{entry.unique_id}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{entry.unique_id}_account")},
            name="Comelit Intercom",
            manufacturer="Comelit",
            model="ViP account",
        )

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.journal.add_listener(self.async_write_ha_state))


class ComelitLastCallSensor(_JournalSensor):
    """When somebody last rang, with the latest calls as an attribute."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _unrecorded_attributes = frozenset({"calls"})

    def __init__(self, entry: ComelitConfigEntry) -> None:
        super().__init__(entry, "last_call")

    @property
    def native_value(self) -> datetime | None:
        calls = self.journal.calls
        return dt_util.parse_datetime(calls[0]["time"]) if calls else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"calls": self.journal.calls[:CALLS_IN_ATTRIBUTES]}


class ComelitCallsTodaySensor(_JournalSensor):
    """Number of calls since midnight."""

    _attr_state_class = SensorStateClass.TOTAL

    def __init__(self, entry: ComelitConfigEntry) -> None:
        super().__init__(entry, "calls_today")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()

        @callback
        def _midnight(_now: datetime) -> None:
            self.async_write_ha_state()

        self.async_on_remove(
            async_track_time_change(self.hass, _midnight, hour=0, minute=0, second=0)
        )

    @property
    def native_value(self) -> int:
        return self.journal.today()
