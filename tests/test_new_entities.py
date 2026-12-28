"""Entities: lock view, push video sensor, last visitor image, diagnostics, models."""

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
from custom_components.comelit_intercom.const import CONF_SNAPSHOT_ON_RING, DOMAIN
from custom_components.comelit_intercom.image import ComelitLastVisitorImage
from custom_components.comelit_intercom.media import VideoManager

ROOT = Path(__file__).parents[1] / "custom_components" / "comelit_intercom"


@pytest.fixture
async def hass(tmp_path):
    instance = HomeAssistant(str(tmp_path))
    instance.config_entries = config_entries.ConfigEntries(instance, {})
    yield instance
    await instance.async_stop(force=True)


def entry(options=None):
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
        options=options if options is not None else {"resolution": "HD"},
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


def test_button_name_and_icon_come_from_translations_and_icons():
    account = entry()
    button = ComelitReleaseButton(account, account.runtime_data.endpoints[1])
    assert button.translation_key == "activate"
    assert "_attr_name" not in vars(type(button))
    assert "_attr_icon" not in vars(type(button))
    fr = json.loads((ROOT / "translations" / "fr.json").read_text(encoding="utf-8"))
    assert fr["entity"]["button"]["activate"]["name"] == "Ouvrir"
    icons = json.loads((ROOT / "icons.json").read_text(encoding="utf-8"))
    assert icons["entity"]["button"]["activate"]["default"] == "mdi:door-open"


def test_translations_have_same_keys():
    def keys(data, prefix=""):
        out = set()
        for key, value in data.items():
            out.add(prefix + key)
            if isinstance(value, dict):
                out |= keys(value, prefix + key + ".")
        return out

    strings = json.loads((ROOT / "strings.json").read_text(encoding="utf-8"))
    for name in ("en.json", "fr.json"):
        assert keys(
            json.loads((ROOT / "translations" / name).read_text(encoding="utf-8"))
        ) == keys(strings)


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


async def test_lock_async_lock_cancels_pending_relock(hass, monkeypatch):
    monkeypatch.setattr(lock, "LOCK_OPEN_DISPLAY", 10)
    account = entry()
    door = lock.ComelitDoorLock(account, account.runtime_data.endpoints[1])
    door.hass = hass
    door.async_write_ha_state = Mock()
    await door.async_open()
    assert door._relock is not None
    await door.async_lock()
    assert door._relock is None
    assert door.is_locked and not door.is_open


async def test_lock_failures_flush_state_and_are_translated(hass):
    account = entry()
    door = lock.ComelitDoorLock(account, account.runtime_data.endpoints[1])
    door.hass = hass
    door.async_write_ha_state = Mock()
    account.runtime_data.client.release.side_effect = ComelitError("offline")
    with pytest.raises(HomeAssistantError) as err:
        await door.async_unlock()
    assert err.value.translation_domain == DOMAIN
    assert err.value.translation_key == "release_failed"
    assert door.is_locked and not door.is_opening
    # Must write state both when entering opening and in finally when clearing it.
    assert door.async_write_ha_state.call_count == 2
    account.runtime_data.client.release.side_effect = ComelitAuthError("expired")
    with pytest.raises(HomeAssistantError) as auth_err:
        await door.async_unlock()
    assert auth_err.value.translation_domain == DOMAIN
    assert auth_err.value.translation_key == "auth_failed"
    assert not door.is_opening
    account.async_start_reauth.assert_called_once_with(hass)


async def test_video_sensor_pushes_local_state_without_polling(hass):
    account = entry()
    video = account.runtime_data.videos["camera#1"]
    sensor = ComelitVideoSensor(account, account.runtime_data.endpoints[0])
    sensor.hass = hass
    sensor.async_write_ha_state = Mock()
    assert sensor.should_poll is False
    assert sensor._unrecorded_attributes == frozenset(
        {"frames_in_session", "last_image_at"}
    )
    await sensor.async_added_to_hass()
    assert sensor.is_on is False
    assert sensor.extra_state_attributes["resolution_requested"] == "HD"
    assert sensor.extra_state_attributes["last_error"] is None
    assert "last_image_at" in sensor.extra_state_attributes
    assert "last_image_age" not in sensor.extra_state_attributes
    video._defer_retry(ComelitError("HTTP 504"))
    assert sensor.extra_state_attributes["cooling_down"] is True
    assert sensor.extra_state_attributes["last_error"] == "HTTP 504"
    sensor.async_write_ha_state.assert_called_once()
    account.runtime_data.client.offer.assert_not_awaited()
    await video.close()


async def test_last_visitor_image_updates_on_snapshot_and_optional_ring(hass):
    account = entry(options={"resolution": "HD", CONF_SNAPSHOT_ON_RING: True})
    account.runtime_data.videos["camera#1"] = AsyncMock()
    account.runtime_data.videos["camera#1"].image.return_value = b"ring-jpeg"
    image_entity = ComelitLastVisitorImage(
        hass, account, account.runtime_data.endpoints[0]
    )
    image_entity.async_write_ha_state = Mock()
    await image_entity.async_added_to_hass()
    assert await image_entity.async_image() is None
    assert image_entity.image_last_updated is None

    account.runtime_data.notify_snapshot("camera#1", b"snapshot-jpeg")
    assert await image_entity.async_image() == b"snapshot-jpeg"
    assert image_entity.image_last_updated is not None

    account.runtime_data.notify_ring({"title": "Ring"})
    await hass.async_block_till_done()
    assert await image_entity.async_image() == b"ring-jpeg"
    await image_entity.async_will_remove_from_hass()

    # Restores persisted snapshot after restart / reload.
    restored = ComelitLastVisitorImage(hass, account, account.runtime_data.endpoints[0])
    restored.async_write_ha_state = Mock()
    await restored.async_added_to_hass()
    assert await restored.async_image() == b"ring-jpeg"
    assert restored.image_last_updated is not None
    await restored.async_will_remove_from_hass()


async def test_diagnostics_are_redacted(hass, monkeypatch):
    monkeypatch.setattr(
        diagnostics,
        "async_get_integration",
        AsyncMock(return_value=SimpleNamespace(version="0.3.6")),
    )
    account = entry(
        options={
            "resolution": "HD",
            "notification_sensors": ["sensor.private_phone_last_notification"],
        }
    )
    account.runtime_data.client.discover_raw.return_value = [
        {
            "endpointId": "secret-endpoint-id",
            "friendlyName": "Private Home",
            "serial": "SN123",
            "serialNumber": "SN456",
            "mac": "AA:BB:CC:DD:EE:FF",
            "macAddress": "11:22:33:44:55:66",
            "accountId": "ACC-999",
            "apartment": "Apt 42",
            "deviceId": "DEV-007",
            "cookie": {"secret": "x"},
        }
    ]
    result = await diagnostics.async_get_config_entry_diagnostics(hass, account)
    text = json.dumps(result)
    for sensitive in (
        "secret",
        "user@example.invalid",
        "private_phone",
        "secret-endpoint-id",
        "Private Home",
        "SN123",
        "SN456",
        "AA:BB:CC:DD:EE:FF",
        "11:22:33:44:55:66",
        "ACC-999",
        "Apt 42",
        "DEV-007",
    ):
        assert sensitive not in text
    assert result["version"] == "0.3.6"
    assert result["entry"]["options"]["notification_sensors"] == "**REDACTED**"
    assert result["endpoints"][0]["video"]["connected"] is False
    assert result["endpoints"][1]["model"] == "ViP door release"
    assert result["cloud_discovery_raw"][0]["cookie"] == "**REDACTED**"
    assert result["cloud_discovery_raw"][0]["endpointId"] == "**REDACTED**"
