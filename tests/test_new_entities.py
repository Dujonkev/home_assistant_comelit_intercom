"""Entities added in 0.2.0: lock view, video sensor, diagnostics, models."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from custom_components.comelit_intercom import ComelitData, diagnostics, lock
from custom_components.comelit_intercom.api import (
    ComelitAuthError,
    ComelitError,
    Endpoint,
)
from custom_components.comelit_intercom.binary_sensor import ComelitVideoSensor
from custom_components.comelit_intercom.button import ComelitReleaseButton
from custom_components.comelit_intercom.media import VideoManager

ROOT = Path(__file__).parents[1] / "custom_components" / "comelit_intercom"


@pytest.fixture
async def hass(tmp_path):
    instance = HomeAssistant(str(tmp_path))
    instance.config_entries = config_entries.ConfigEntries(instance, {})
    yield instance
    await instance.async_stop(force=True)


def entry():
    camera = Endpoint("camera#1", "Entrée", ("RTCSessionController",), ("CAMERA",))
    door = Endpoint("lock#1", "Porte", ("PowerController",), ("DOOR",))
    video = VideoManager(AsyncMock(), camera.id, "HD")
    runtime = ComelitData(AsyncMock(), [camera, door], {camera.id: video})
    return SimpleNamespace(
        unique_id="user@example.invalid",
        title="user@example.invalid",
        data={"email": "user@example.invalid", "password": "secret"},
        entry_id="test",
        runtime_data=runtime,
        options={"resolution": "HD"},
        async_start_reauth=Mock(),
    )


def test_models_follow_capabilities():
    assert Endpoint("a", "a", ("RTCSessionController",), ()).model == "ViP camera"
    assert Endpoint("a", "a", ("PowerController",), ("DOOR",)).model == (
        "ViP door release"
    )
    assert Endpoint("a", "a", ("PowerController",), ()).model == (
        "ViP door release / relay"
    )
    assert Endpoint("a", "a", (), ()).model == "ViP endpoint"


def test_button_name_comes_from_translations():
    account = entry()
    button = ComelitReleaseButton(account, account.runtime_data.endpoints[1])
    assert button.translation_key == "activate"
    assert "_attr_name" not in vars(type(button))
    fr = json.loads((ROOT / "translations" / "fr.json").read_text())
    assert fr["entity"]["button"]["activate"]["name"] == "Ouvrir"


def test_translations_have_same_keys():
    def keys(data, prefix=""):
        out = set()
        for key, value in data.items():
            out.add(prefix + key)
            if isinstance(value, dict):
                out |= keys(value, prefix + key + ".")
        return out

    strings = json.loads((ROOT / "strings.json").read_text())
    for name in ("en.json", "fr.json"):
        assert keys(json.loads((ROOT / "translations" / name).read_text())) == keys(
            strings
        )


async def test_lock_opens_then_shows_locked_again(hass, monkeypatch):
    monkeypatch.setattr(lock, "LOCK_OPEN_DISPLAY", 0.05)
    account = entry()
    door = lock.ComelitDoorLock(account, account.runtime_data.endpoints[1])
    door.hass = hass
    door.async_write_ha_state = Mock()
    assert door.is_locked and not door.entity_registry_enabled_default
    await door.async_open()
    account.runtime_data.client.release.assert_awaited_once_with(door.endpoint)
    assert door.is_open and not door.is_locked
    await asyncio.sleep(0.2)
    assert door.is_locked and not door.is_open


async def test_lock_failures_are_reported(hass):
    account = entry()
    door = lock.ComelitDoorLock(account, account.runtime_data.endpoints[1])
    door.hass = hass
    door.async_write_ha_state = Mock()
    account.runtime_data.client.release.side_effect = ComelitError("offline")
    with pytest.raises(HomeAssistantError, match="not confirmed"):
        await door.async_unlock()
    assert door.is_locked and not door.is_opening
    account.runtime_data.client.release.side_effect = ComelitAuthError("expired")
    with pytest.raises(HomeAssistantError):
        await door.async_unlock()
    account.async_start_reauth.assert_called_once_with(hass)


async def test_video_sensor_reports_local_state(hass):
    account = entry()
    sensor = ComelitVideoSensor(account, account.runtime_data.endpoints[0])
    await sensor.async_update()
    assert sensor.is_on is False
    assert sensor.extra_state_attributes["resolution_requested"] == "HD"
    assert sensor.extra_state_attributes["last_error"] is None
    account.runtime_data.videos["camera#1"]._defer_retry(ComelitError("HTTP 504"))
    await sensor.async_update()
    assert sensor.extra_state_attributes["cooling_down"] is True
    assert sensor.extra_state_attributes["last_error"] == "HTTP 504"
    account.runtime_data.client.offer.assert_not_awaited()


async def test_diagnostics_are_redacted(hass, monkeypatch):
    monkeypatch.setattr(
        diagnostics,
        "async_get_integration",
        AsyncMock(return_value=SimpleNamespace(version="0.2.0")),
    )
    account = entry()
    account.runtime_data.client.discover_raw.return_value = [
        {"endpointId": "camera#1", "cookie": {"secret": "x"}}
    ]
    result = await diagnostics.async_get_config_entry_diagnostics(hass, account)
    text = json.dumps(result)
    assert "secret" not in text and "user@example.invalid" not in text
    assert result["version"] == "0.2.0"
    assert result["endpoints"][0]["video"]["connected"] is False
    assert result["endpoints"][1]["model"] == "ViP door release"
    assert result["cloud_discovery_raw"][0]["cookie"] == "**REDACTED**"
