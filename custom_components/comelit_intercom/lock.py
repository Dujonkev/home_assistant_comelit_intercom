"""Optional lock view of a door release, for voice assistants and HomeKit.

The Comelit API only accepts a momentary release command and never reports the
physical lock position. This entity therefore uses an assumed state: it shows
"open" for a few seconds after an accepted command, then "locked" again. It is
created disabled; the Activate button stays the reference control.
"""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from homeassistant.components.lock import LockEntity, LockEntityFeature
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later

from .api import ComelitAuthError, ComelitError, Endpoint
from .const import DOMAIN, LOCK_OPEN_DISPLAY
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
        ComelitDoorLock(entry, endpoint)
        for endpoint in entry.runtime_data.endpoints
        if endpoint.power
    )


class ComelitDoorLock(ComelitEntity, LockEntity):
    _attr_translation_key = "door"
    _attr_assumed_state = True
    _attr_supported_features = LockEntityFeature.OPEN
    _attr_entity_registry_enabled_default = False

    def __init__(self, entry: ComelitConfigEntry, endpoint: Endpoint) -> None:
        super().__init__(entry, endpoint)
        self._attr_unique_id = f"{entry.unique_id}_{endpoint.id}_lock"
        self._attr_is_locked = True
        self._attr_is_open = False
        self._attr_is_opening = False
        self._relock: CALLBACK_TYPE | None = None

    async def _release(self) -> None:
        self._attr_is_opening = True
        self.async_write_ha_state()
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
        else:
            self._attr_is_locked = False
            self._attr_is_open = True
            if self._relock:
                self._relock()
            self._relock = async_call_later(
                self.hass, LOCK_OPEN_DISPLAY, self._back_locked
            )
        finally:
            self._attr_is_opening = False
            self.async_write_ha_state()

    @callback
    def _back_locked(self, _now: datetime) -> None:
        self._relock = None
        self._attr_is_locked = True
        self._attr_is_open = False
        self.async_write_ha_state()

    async def async_open(self, **kwargs: Any) -> None:
        await self._release()

    async def async_unlock(self, **kwargs: Any) -> None:
        await self._release()

    async def async_lock(self, **kwargs: Any) -> None:
        # The door locks itself after the release; nothing to send.
        if self._relock:
            self._relock()
            self._relock = None
        self._attr_is_locked = True
        self._attr_is_open = False
        self.async_write_ha_state()

    async def async_will_remove_from_hass(self) -> None:
        if self._relock:
            self._relock()
            self._relock = None
        await super().async_will_remove_from_hass()
