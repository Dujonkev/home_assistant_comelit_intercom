"""Ring detection from the Comelit app notification on a phone."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant

from custom_components.comelit_intercom import ComelitData, event
from custom_components.comelit_intercom.api import Endpoint

PHONE = "sensor.galaxy_s24kevin_last_notification"
REMOVED = "sensor.galaxy_s24kevin_last_removed_notification"


@pytest.fixture
async def hass(tmp_path):
    instance = HomeAssistant(str(tmp_path))
    instance.config_entries = config_entries.ConfigEntries(instance, {})
    await instance.async_start()
    yield instance
    await instance.async_stop(force=True)


def entry(sensors=(PHONE,)):
    endpoints = [
        Endpoint(
            "cam",
            "Intercom 21",
            ("DoorbellEventSource", "RTCSessionController"),
            ("INTERCOM",),
        ),
        Endpoint("bell", "Kevin", ("DoorbellEventSource",), ("DOORBELL",)),
    ]
    return SimpleNamespace(
        unique_id="user@example.invalid",
        runtime_data=ComelitData(AsyncMock(), endpoints, {}),
        options={"notification_sensors": list(sensors)},
    )


async def make(hass, account):
    ring = event.ComelitRingEvent(account)
    ring.hass = hass
    ring.entity_id = "event.interphone_comelit_sonnette"
    ring.async_write_ha_state = Mock()
    ring._trigger_event = Mock(wraps=ring._trigger_event)
    await ring.async_added_to_hass()
    return ring


def test_removed_sensor_name():
    assert event.removed_sensor(PHONE) == REMOVED
    assert event.removed_sensor("sensor.other") is None


async def test_unavailable_without_phone(hass):
    ring = await make(hass, entry(()))
    assert not ring.available


async def test_comelit_notification_rings_once_then_ends(hass):
    ring = await make(hass, entry())
    assert ring.available
    comelit = {
        "package": "com.comelit.bigapp",
        "android.title": "Appel",
        "android.text": "Appel de Kevin",
    }
    hass.states.async_set(PHONE, "Appel de Kevin", comelit)
    await hass.async_block_till_done()
    hass.states.async_set(PHONE, "Appel de Kevin…", comelit)
    await hass.async_block_till_done()
    hass.states.async_set(PHONE, "Message", {"package": "com.whatsapp"})
    await hass.async_block_till_done()
    calls = ring._trigger_event.call_args_list
    assert [c.args[0] for c in calls] == ["ring"]
    assert calls[0].args[1]["doorbell"] == "Kevin"
    assert calls[0].args[1]["phone"] == PHONE
    hass.states.async_set(REMOVED, "Appel de Kevin", comelit)
    await hass.async_block_till_done()
    assert [c.args[0] for c in ring._trigger_event.call_args_list] == [
        "ring",
        "call_ended",
    ]


async def test_no_entity_without_doorbell_source(hass):
    account = entry()
    account.runtime_data.endpoints = [Endpoint("l", "Lock", ("PowerController",), ())]
    add = Mock()
    await event.async_setup_entry(hass, account, add)
    add.assert_not_called()


async def test_comelit_service_notification_is_not_a_ring(hass):
    ring = await make(hass, entry())
    hass.states.async_set(
        PHONE,
        "Comelit Service is running",
        {
            "package": "com.comelit.bigapp",
            "category": "service",
            "android.title": "Comelit",
            "android.text": "Comelit Service is running",
        },
    )
    await hass.async_block_till_done()
    ring._trigger_event.assert_not_called()
