"""Account setup, reauthentication, reconfiguration and video preferences."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

import probatio as vol
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntry, ConfigFlowResult
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import ComelitAuthError, ComelitClient, ComelitError
from .const import (
    CONF_IGNORED_KEYWORDS,
    CONF_NOTIFY_PACKAGE,
    CONF_NOTIFY_SENSORS,
    CONF_RESOLUTION,
    CONF_SNAPSHOT_ON_RING,
    DEFAULT_IGNORED_KEYWORDS,
    DEFAULT_NOTIFY_PACKAGE,
    DEFAULT_RESOLUTION,
    DOMAIN,
)

_LOGGER = logging.getLogger(__name__)

USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_EMAIL): TextSelector(
            TextSelectorConfig(type=TextSelectorType.EMAIL)
        ),
        vol.Required(CONF_PASSWORD): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD)
        ),
    }
)


class ComelitConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Validate credentials using discovery only; never activate a relay."""

    VERSION = 1

    @callback
    def _async_save_and_abort(
        self,
        entry: ConfigEntry,
        reason: str = "reconfigure_successful",
        *,
        data_updates: Mapping[str, Any] | None = None,
        **changes: Any,
    ) -> ConfigFlowResult:
        """Enregistre les réglages, recharge une seule fois et termine.

        L'écouteur de mise à jour recharge déjà l'intégration : on ne le fait nous-mêmes
        que s'il n'est pas là (entrée en erreur) ou si rien n'a changé.
        """
        if data_updates is not None:
            changes["data"] = {**entry.data, **data_updates}
        listening = bool(entry.update_listeners)
        changed = self.hass.config_entries.async_update_entry(entry, **changes)
        if not (changed and listening):
            self.hass.config_entries.async_schedule_reload(entry.entry_id)
        return self.async_abort(reason=reason)

    async def _validate(self, data: Mapping[str, Any]) -> dict[str, str]:
        client = ComelitClient(
            async_get_clientsession(self.hass), data[CONF_EMAIL], data[CONF_PASSWORD]
        )
        try:
            endpoints = await client.discover()
        except ComelitAuthError:
            return {"base": "invalid_auth"}
        except ComelitError:
            return {"base": "cannot_connect"}
        except Exception:
            _LOGGER.exception("Unexpected error while validating Comelit account")
            return {"base": "unknown"}
        if not any(endpoint.camera or endpoint.power for endpoint in endpoints):
            return {"base": "no_devices"}
        return {}

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        suggested: dict[str, Any] = {}
        if user_input is not None:
            normalized_email = user_input[CONF_EMAIL].strip().lower()
            suggested = {CONF_EMAIL: normalized_email}
            user_input = {
                **user_input,
                CONF_EMAIL: normalized_email,
            }
            await self.async_set_unique_id(normalized_email)
            self._abort_if_unique_id_configured()
            if not (errors := await self._validate(user_input)):
                return self.async_create_entry(title=normalized_email, data=user_input)
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(USER_SCHEMA, suggested),
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {**entry.data, CONF_PASSWORD: user_input[CONF_PASSWORD]}
            if not (errors := await self._validate(data)):
                return self._async_save_and_abort(
                    entry, "reauth_successful", data_updates=data
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_PASSWORD): TextSelector(
                        TextSelectorConfig(type=TextSelectorType.PASSWORD)
                    ),
                }
            ),
            description_placeholders={"email": entry.data[CONF_EMAIL]},
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Allow proactively changing account credentials."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        suggested_email = entry.data[CONF_EMAIL]
        if user_input is not None:
            normalized_email = user_input[CONF_EMAIL].strip().lower()
            suggested_email = normalized_email
            data = {
                CONF_EMAIL: normalized_email,
                CONF_PASSWORD: user_input[CONF_PASSWORD],
            }
            await self.async_set_unique_id(normalized_email)
            if normalized_email != entry.unique_id:
                self._abort_if_unique_id_configured()
            if not (errors := await self._validate(data)):
                return self._async_save_and_abort(
                    entry,
                    unique_id=normalized_email,
                    title=normalized_email,
                    data_updates=data,
                )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                USER_SCHEMA, {CONF_EMAIL: suggested_email}
            ),
            errors=errors,
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> ComelitOptionsFlow:
        return ComelitOptionsFlow()


class ComelitOptionsFlow(config_entries.OptionsFlow):
    """Video resolution, visitor snapshot behavior and ring detection options."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        options = self.config_entry.options
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_RESOLUTION,
                        default=options.get(CONF_RESOLUTION, DEFAULT_RESOLUTION),
                    ): vol.In(["HD", "SD"]),
                    vol.Optional(
                        CONF_NOTIFY_SENSORS,
                        default=options.get(CONF_NOTIFY_SENSORS, []),
                    ): EntitySelector(
                        EntitySelectorConfig(
                            domain="sensor", integration="mobile_app", multiple=True
                        )
                    ),
                    vol.Required(
                        CONF_NOTIFY_PACKAGE,
                        default=options.get(
                            CONF_NOTIFY_PACKAGE, DEFAULT_NOTIFY_PACKAGE
                        ),
                    ): TextSelector(),
                    vol.Optional(
                        CONF_IGNORED_KEYWORDS,
                        default=list(
                            options.get(CONF_IGNORED_KEYWORDS, DEFAULT_IGNORED_KEYWORDS)
                        ),
                    ): TextSelector(TextSelectorConfig(multiple=True)),
                    vol.Optional(
                        CONF_SNAPSHOT_ON_RING,
                        default=bool(options.get(CONF_SNAPSHOT_ON_RING, False)),
                    ): BooleanSelector(),
                }
            ),
        )
