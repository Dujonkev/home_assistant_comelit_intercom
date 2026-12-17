"""Downloadable diagnostics, redacted for sharing on GitHub or the HACF forum."""

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.loader import async_get_integration

from .api import ComelitError
from .const import DOMAIN

TO_REDACT = {CONF_EMAIL, CONF_PASSWORD, "title", "unique_id"}
# Keys of the raw cloud answer that could identify the account or a session.
RAW_REDACT = {"cookie", "token", "accessToken", "access_token", "ownerUuid", "userId"}


async def async_get_config_entry_diagnostics(hass, entry) -> dict:
    data = entry.runtime_data
    integration = await async_get_integration(hass, DOMAIN)
    try:
        raw = async_redact_data(await data.client.discover_raw(), RAW_REDACT)
    except ComelitError as err:
        raw = {"error": str(err)}
    return {
        "version": str(integration.version),
        "entry": async_redact_data(
            {
                "title": entry.title,
                "unique_id": entry.unique_id,
                "data": dict(entry.data),
                "options": dict(entry.options),
            },
            TO_REDACT,
        ),
        "endpoints": [
            {
                "name": endpoint.name,
                "model": endpoint.model,
                "doorbell": endpoint.doorbell,
                "capabilities": list(endpoint.capabilities),
                "categories": list(endpoint.categories),
                "video": (
                    data.videos[endpoint.id].status()
                    if endpoint.id in data.videos
                    else None
                ),
            }
            for endpoint in data.endpoints
        ],
        # Everything the cloud says about each device, to look for call events.
        "cloud_discovery_raw": raw,
    }
