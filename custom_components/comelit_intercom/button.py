"""Momentary commands: the API provides no reliable locked/unlocked state."""

from __future__ import annotations

from typing import TYPE_CHECKING

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import ComelitAuthError, ComelitError, Endpoint
from .const import DOMAIN
from .entity import ComelitEntity

if TYPE_CHECKING:
    from . import ComelitConfigEntry

PARALLEL_UPDATES = 1


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ComelitConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    async_add_entities(
        ComelitReleaseButton(entry, endpoint)
        for endpoint in entry.runtime_data.endpoints
        if endpoint.power
    )


class ComelitReleaseButton(ComelitEntity, ButtonEntity):
    _attr_translation_key = "activate"

    def __init__(self, entry: ComelitConfigEntry, endpoint: Endpoint) -> None:
        super().__init__(entry, endpoint)
        self._attr_unique_id = f"{entry.unique_id}_{endpoint.id}_activate"

    async def async_press(self) -> None:
        try:
            await self.entry.runtime_data.client.release(self.endpoint)
        except ComelitAuthError as err:
            self.start_reauth()
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="auth_failed",
                translation_placeholders={"error": str(err)},
            ) from err
        except ComelitError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="release_failed",
                translation_placeholders={"error": str(err)},
            ) from err
