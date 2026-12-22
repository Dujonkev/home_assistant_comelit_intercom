"""Device identity shared by the camera, image, lock and release-button entities."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from .api import Endpoint
from .const import DOMAIN

if TYPE_CHECKING:
    from . import ComelitConfigEntry


class ComelitEntity(Entity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: ComelitConfigEntry, endpoint: Endpoint) -> None:
        self.entry = entry
        self.endpoint = endpoint
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, endpoint.id)},
            name=endpoint.name,
            manufacturer="Comelit",
            model=endpoint.model,
        )

    def start_reauth(self) -> None:
        self.entry.async_start_reauth(self.hass)
