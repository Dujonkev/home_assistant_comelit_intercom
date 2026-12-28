"""Check real Home Assistant interfaces with mocked Comelit I/O."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import (
    ConfigEntryAuthFailed,
    ConfigEntryNotReady,
    HomeAssistantError,
    ServiceValidationError,
)

from custom_components.comelit_intercom import (
    ComelitData,
    async_remove_config_entry_device,
    async_remove_entry,
    async_setup,
    async_setup_entry,
    async_unload_entry,
    config_flow,
)
from custom_components.comelit_intercom.api import (
    ComelitAuthError,
    ComelitError,
    Endpoint,
)
from custom_components.comelit_intercom.button import ComelitReleaseButton
from custom_components.comelit_intercom.camera import ComelitCamera
from custom_components.comelit_intercom.const import DOMAIN


@pytest.fixture
async def hass(tmp_path, monkeypatch):
    import custom_components.comelit_intercom as integration

    monkeypatch.setattr(integration, "async_get_clientsession", Mock())
    monkeypatch.setattr(config_flow, "async_get_clientsession", Mock())
    instance = HomeAssistant(str(tmp_path))
    instance.config_entries = config_entries.ConfigEntries(instance, {})
    yield instance
    await instance.async_stop(force=True)


def entry():
    camera = Endpoint("camera#1", "Entrada", ("RTCSessionController",), ("CAMERA",))
    lock = Endpoint("lock#1", "Fechadura entrada", ("PowerController",), ())
    runtime = ComelitData(AsyncMock(), [camera, lock], {camera.id: AsyncMock()})
    return SimpleNamespace(
        unique_id="user@example.invalid",
        data={"email": "user@example.invalid", "password": "fake"},
        entry_id="test",
        runtime_data=runtime,
        options={},
        async_start_reauth=Mock(),
        async_on_unload=Mock(),
        add_update_listener=Mock(),
    )


async def test_config_flow_validates_discovery_without_actuation(hass, monkeypatch):
    fake = AsyncMock()
    fake.discover.return_value = entry().runtime_data.endpoints
    monkeypatch.setattr(config_flow, "ComelitClient", Mock(return_value=fake))
    flow = config_flow.ComelitConfigFlow()
    flow.hass, flow.context = hass, {"source": "user"}
    flow.async_set_unique_id = AsyncMock()
    flow._abort_if_unique_id_configured = Mock()
    flow.handler = DOMAIN
    result = await flow.async_step_user(
        {"email": " User@example.invalid ", "password": "fake"}
    )
    assert result["type"] == "create_entry"
    assert result["data"]["email"] == "user@example.invalid"
    fake.discover.assert_awaited_once()
    fake.release.assert_not_awaited()
    fake.offer.assert_not_awaited()


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        (ComelitAuthError("invalid"), "invalid_auth"),
        (ComelitError("offline"), "cannot_connect"),
        (RuntimeError("unexpected"), "unknown"),
        (None, "no_devices"),
    ],
)
async def test_config_flow_errors(hass, monkeypatch, failure, expected):
    fake = AsyncMock()
    fake.discover.side_effect = failure
    fake.discover.return_value = []
    monkeypatch.setattr(config_flow, "ComelitClient", Mock(return_value=fake))
    flow = config_flow.ComelitConfigFlow()
    flow.hass, flow.context, flow.handler = hass, {"source": "user"}, DOMAIN
    flow.async_set_unique_id = AsyncMock()
    flow._abort_if_unique_id_configured = Mock()
    result = await flow.async_step_user(
        {"email": "user@example.invalid", "password": "fake"}
    )
    assert result["errors"] == {"base": expected}


async def test_reauthentication_updates_existing_entry(hass, monkeypatch):
    account = entry()
    fake = AsyncMock()
    fake.discover.return_value = account.runtime_data.endpoints
    monkeypatch.setattr(config_flow, "ComelitClient", Mock(return_value=fake))
    flow = config_flow.ComelitConfigFlow()
    flow.hass, flow.context, flow.handler = hass, {"source": "reauth"}, DOMAIN
    flow._get_reauth_entry = Mock(return_value=account)
    flow._async_save_and_abort = Mock(
        return_value={"type": "abort", "reason": "reauth_successful"}
    )
    result = await flow.async_step_reauth_confirm({"password": "new-fake"})
    assert result["reason"] == "reauth_successful"
    assert (
        flow._async_save_and_abort.call_args.kwargs["data_updates"]["password"]
        == "new-fake"
    )


async def test_reconfigure_updates_credentials(hass, monkeypatch):
    account = entry()
    fake = AsyncMock()
    fake.discover.return_value = account.runtime_data.endpoints
    monkeypatch.setattr(config_flow, "ComelitClient", Mock(return_value=fake))
    flow = config_flow.ComelitConfigFlow()
    flow.hass, flow.context, flow.handler = hass, {"source": "reconfigure"}, DOMAIN
    flow._get_reconfigure_entry = Mock(return_value=account)
    flow.async_set_unique_id = AsyncMock()
    flow._abort_if_unique_id_configured = Mock()
    flow._async_save_and_abort = Mock(
        return_value={"type": "abort", "reason": "reconfigure_successful"}
    )
    result = await flow.async_step_reconfigure(
        {"email": " New@example.invalid ", "password": "updated"}
    )
    assert result["reason"] == "reconfigure_successful"
    kwargs = flow._async_save_and_abort.call_args.kwargs
    assert kwargs["unique_id"] == "new@example.invalid"
    assert kwargs["data_updates"] == {
        "email": "new@example.invalid",
        "password": "updated",
    }


async def test_options_flow_saves_without_legacy_title(hass, monkeypatch):
    account = entry()
    monkeypatch.setattr(
        hass.config_entries,
        "async_get_known_entry",
        Mock(return_value=account),
    )
    flow = config_flow.ComelitOptionsFlow()
    flow.hass = hass
    flow.handler = account.entry_id
    form = await flow.async_step_init()
    assert form["type"] == "form"
    assert form["step_id"] == "init"
    submitted = {
        "resolution": "SD",
        "notification_sensors": ["sensor.phone_1_last_notification"],
        "notification_package": "com.comelit.bigapp",
        "ignored_keywords": ["service is running", "missed call"],
        "snapshot_on_ring": True,
    }
    result = await flow.async_step_init(submitted)
    assert result["type"] == "create_entry"
    assert result["data"] == submitted
    assert result.get("title") in (None, "")


async def test_button_dispatch_and_auth_recovery(hass):
    account = entry()
    button = ComelitReleaseButton(account, account.runtime_data.endpoints[1])
    button.hass = hass
    await button.async_press()
    account.runtime_data.client.release.assert_awaited_once_with(button.endpoint)
    account.runtime_data.client.release.side_effect = ComelitAuthError("expired")
    with pytest.raises(HomeAssistantError) as err:
        await button.async_press()
    assert err.value.translation_domain == DOMAIN
    assert err.value.translation_key == "auth_failed"
    account.async_start_reauth.assert_called_once_with(hass)


async def test_camera_image_and_record_path_permissions(hass, tmp_path):
    account = entry()
    camera = ComelitCamera(account, account.runtime_data.endpoints[0])
    camera.hass = hass
    camera.async_write_ha_state = Mock()
    camera.video.image.return_value = b"jpeg"
    assert await camera.async_camera_image() == b"jpeg"
    assert camera.frame_interval == 0.25
    assert camera.entity_registry_enabled_default
    with pytest.raises(ServiceValidationError) as not_allowed:
        await camera.async_record(str(tmp_path / "out.mp4"))
    assert not_allowed.value.translation_key == "path_not_allowed"
    camera.video.record.assert_not_awaited()
    hass.config.allowlist_external_dirs = {str(tmp_path)}
    await camera.async_record(str(tmp_path / "out.mp4"), 3)
    camera.video.record.assert_awaited_once_with(tmp_path / "out.mp4", 3)
    assert not camera.is_recording
    with pytest.raises(ServiceValidationError) as relative:
        await camera.async_record("relative.mp4")
    assert relative.value.translation_key == "relative_path"


async def test_removing_camera_entity_does_not_close_shared_video_manager(hass):
    account = entry()
    camera = ComelitCamera(account, account.runtime_data.endpoints[0])
    camera.hass = hass
    await camera.async_will_remove_from_hass()
    camera.video.close.assert_not_awaited()


async def test_non_camera_rtc_endpoints_disabled_by_default(hass):
    account = entry()
    endpoint = Endpoint("camera#1", "Switchboard", ("RTCSessionController",), ())
    assert not ComelitCamera(account, endpoint).entity_registry_enabled_default


async def test_camera_transient_failure_is_logged_once_until_recovery(hass, caplog):
    account = entry()
    camera = ComelitCamera(account, account.runtime_data.endpoints[0])
    camera.hass = hass
    camera.video.image.side_effect = ComelitError("Comelit request failed (HTTP 500)")
    assert await camera.async_camera_image() is None
    assert await camera.async_camera_image() is None
    warnings = [r for r in caplog.records if r.levelname == "WARNING"]
    assert len(warnings) == 1
    assert "HTTP 500" in warnings[0].message
    assert not warnings[0].exc_info
    account.async_start_reauth.assert_not_called()
    camera.video.image.side_effect = None
    camera.video.image.return_value = b"jpeg"
    assert await camera.async_camera_image() == b"jpeg"
    camera.video.image.side_effect = ComelitError("No video frames arrived")
    assert await camera.async_camera_image() is None
    assert len([r for r in caplog.records if r.levelname == "WARNING"]) == 2


async def test_camera_auth_failure_requests_reauth_without_http_traceback(hass):
    account = entry()
    camera = ComelitCamera(account, account.runtime_data.endpoints[0])
    camera.hass = hass
    camera.video.image.side_effect = ComelitAuthError("expired")
    assert await camera.async_camera_image() is None
    account.async_start_reauth.assert_called_once_with(hass)


async def test_mjpeg_stream_ends_cleanly_on_camera_failure(hass, monkeypatch):
    from homeassistant.components import camera as ha_camera

    account = entry()
    camera = ComelitCamera(account, account.runtime_data.endpoints[0])
    camera.hass = hass
    camera.video.image.side_effect = ComelitError("Comelit request failed (HTTP 500)")
    response = AsyncMock()
    monkeypatch.setattr(ha_camera.web, "StreamResponse", Mock(return_value=response))
    request = Mock()
    result = await ha_camera.async_get_still_stream(
        request, camera.async_camera_image, "image/jpeg", camera.frame_interval
    )
    assert result is response
    response.prepare.assert_awaited_once_with(request)
    response.write.assert_not_awaited()


async def test_recording_failure_remains_visible_to_caller(hass, tmp_path):
    account = entry()
    camera = ComelitCamera(account, account.runtime_data.endpoints[0])
    camera.hass = hass
    camera.async_write_ha_state = Mock()
    hass.config.allowlist_external_dirs = {str(tmp_path)}
    camera.video.record.side_effect = ComelitError("No video frames arrived")
    with pytest.raises(HomeAssistantError) as err:
        await camera.async_record(str(tmp_path / "out.mp4"))
    assert err.value.translation_domain == DOMAIN
    assert err.value.translation_key == "recording_failed"
    assert not camera.is_recording


async def test_actions_registered(hass):
    assert await async_setup(hass, {})
    assert hass.services.has_service(DOMAIN, "record")
    assert hass.services.has_service(DOMAIN, "snapshot")
    assert hass.services.has_service(DOMAIN, "trigger_ring")
    assert hass.services.has_service(DOMAIN, "refresh_devices")


async def test_snapshot_waits_for_video_and_writes_file(hass, tmp_path, monkeypatch):
    import custom_components.comelit_intercom.camera as cam_mod

    account = entry()
    camera = ComelitCamera(account, account.runtime_data.endpoints[0])
    camera.hass = hass
    camera.video.image.return_value = b"jpeg-bytes"
    seen = []
    account.runtime_data.add_snapshot_listener("camera#1", seen.append)
    with pytest.raises(ServiceValidationError):
        await camera.async_snapshot(str(tmp_path / "out.jpg"))
    hass.config.allowlist_external_dirs = {str(tmp_path)}
    with pytest.raises(ServiceValidationError) as bad_ext:
        await camera.async_snapshot(str(tmp_path / "out.png"))
    assert bad_ext.value.translation_key == "invalid_extension"
    await camera.async_snapshot(str(tmp_path / "sub" / "out.jpg"))
    assert (tmp_path / "sub" / "out.jpg").read_bytes() == b"jpeg-bytes"
    assert seen == [b"jpeg-bytes"]
    assert not list((tmp_path / "sub").glob(".comelit-*"))

    # OSError during replace cleans up temp file and wraps in HomeAssistantError.
    monkeypatch.setattr(cam_mod.os, "replace", Mock(side_effect=OSError("disk full")))
    with pytest.raises(HomeAssistantError) as io_err:
        await camera.async_snapshot(str(tmp_path / "sub" / "out2.jpg"))
    assert io_err.value.translation_key == "snapshot_write_failed"
    assert not list((tmp_path / "sub").glob(".comelit-*"))

    camera.video.image.side_effect = ComelitError("Video startup timed out")
    with pytest.raises(HomeAssistantError) as snap_err:
        await camera.async_snapshot(str(tmp_path / "out.jpg"))
    assert snap_err.value.translation_domain == DOMAIN
    assert snap_err.value.translation_key == "snapshot_failed"


async def test_trigger_ring_and_refresh_devices_services(hass, monkeypatch):
    import custom_components.comelit_intercom as integration

    assert await async_setup(hass, {})
    account = entry()
    ring_mock = Mock()
    account.runtime_data.ring_event = ring_mock
    account.runtime_data.client.discover = AsyncMock(
        return_value=account.runtime_data.endpoints
    )
    monkeypatch.setattr(
        hass.config_entries, "async_entries", Mock(return_value=[account])
    )
    reload_mock = AsyncMock()
    monkeypatch.setattr(hass.config_entries, "async_reload", reload_mock)
    store = Mock()
    store.async_save = AsyncMock()
    monkeypatch.setattr(integration, "Store", Mock(return_value=store))

    await hass.services.async_call(
        DOMAIN,
        "trigger_ring",
        {"title": "Front", "text": "Visitor", "source": "ios_shortcut"},
        blocking=True,
    )
    ring_mock.trigger_manual_ring.assert_called_once_with(
        title="Front",
        text="Visitor",
        doorbell=None,
        source="ios_shortcut",
    )

    await hass.services.async_call(DOMAIN, "refresh_devices", {}, blocking=True)
    account.runtime_data.client.discover.assert_awaited_once()
    store.async_save.assert_awaited_once()
    reload_mock.assert_awaited_once_with(account.entry_id)


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        (ComelitAuthError("invalid"), ConfigEntryAuthFailed),
        (ComelitError("offline"), ConfigEntryNotReady),
    ],
)
async def test_entry_setup_failure_classification(hass, monkeypatch, failure, expected):
    import custom_components.comelit_intercom as integration

    fake = AsyncMock()
    fake.discover.side_effect = failure
    monkeypatch.setattr(integration, "ComelitClient", Mock(return_value=fake))
    with pytest.raises(expected):
        await async_setup_entry(hass, entry())


async def test_unload_closes_media_only_if_platforms_unloaded(hass, monkeypatch):
    account = entry()
    unload = AsyncMock(return_value=False)
    monkeypatch.setattr(hass.config_entries, "async_unload_platforms", unload)
    assert not await async_unload_entry(hass, account)
    video = next(iter(account.runtime_data.videos.values()))
    video.close.assert_not_awaited()
    unload.return_value = True
    assert await async_unload_entry(hass, account)
    video.close.assert_awaited_once()


async def test_remove_entry_cleans_up_storage(hass, monkeypatch):
    import custom_components.comelit_intercom as integration

    store = Mock()
    store.async_load = AsyncMock(return_value=[])
    store.async_remove = AsyncMock()
    factory = Mock(return_value=store)
    monkeypatch.setattr(integration, "Store", factory)
    await async_remove_entry(hass, entry())
    # The cached devices and the ring log are both deleted.
    assert [call.args[2] for call in factory.call_args_list] == [
        "comelit_intercom.test.endpoints",
        "comelit_intercom.test.calls",
    ]
    assert store.async_remove.await_count == 2


async def test_remove_config_entry_device_allows_only_stale(hass):
    account = entry()
    active_device = SimpleNamespace(identifiers={(DOMAIN, "camera#1")})
    stale_device = SimpleNamespace(identifiers={(DOMAIN, "old-removed#99")})
    assert not await async_remove_config_entry_device(hass, account, active_device)
    assert await async_remove_config_entry_device(hass, account, stale_device)


async def test_empty_discovery_keeps_cached_devices(hass, monkeypatch):
    import custom_components.comelit_intercom as integration

    fake = AsyncMock()
    fake.discover.return_value = []
    monkeypatch.setattr(integration, "ComelitClient", Mock(return_value=fake))
    store = Mock()
    store.async_load = AsyncMock(return_value=[])
    store.async_save = AsyncMock()
    monkeypatch.setattr(integration, "Store", Mock(return_value=store))
    with pytest.raises(ConfigEntryNotReady):
        await async_setup_entry(hass, entry())
    store.async_save.assert_not_awaited()
