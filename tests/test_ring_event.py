"""Ring detection from the Comelit app notification on phones and manual triggers."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant

from custom_components.comelit_intercom import ComelitData, event
from custom_components.comelit_intercom.api import Endpoint

PHONE = "sensor.phone_1_last_notification"
REMOVED = "sensor.phone_1_last_removed_notification"
PHONE_2 = "sensor.phone_2_last_notification"


@pytest.fixture
async def hass(tmp_path):
    instance = HomeAssistant(str(tmp_path))
    instance.config_entries = config_entries.ConfigEntries(instance, {})
    await instance.async_start()
    yield instance
    await instance.async_stop(force=True)


def entry(sensors=(PHONE,), extra_options=None):
    endpoints = [
        Endpoint(
            "cam",
            "Intercom 21",
            ("DoorbellEventSource", "RTCSessionController"),
            ("INTERCOM",),
        ),
        Endpoint("bell", "Entrance", ("DoorbellEventSource",), ("DOORBELL",)),
    ]
    options = {"notification_sensors": list(sensors)}
    if extra_options:
        options.update(extra_options)
    return SimpleNamespace(
        unique_id="user@example.invalid",
        runtime_data=ComelitData(AsyncMock(), endpoints, {}),
        options=options,
    )


async def make(hass, account):
    ring = event.ComelitRingEvent(account)
    ring.hass = hass
    ring.entity_id = "event.comelit_intercom_doorbell"
    ring.async_write_ha_state = Mock()
    ring._trigger_event = Mock(wraps=ring._trigger_event)
    await ring.async_added_to_hass()
    return ring


def test_removed_sensor_name():
    assert event.removed_sensor(PHONE) == REMOVED
    assert event.removed_sensor("sensor.other") is None


def test_device_name_is_neutral():
    ring = event.ComelitRingEvent(entry())
    assert ring.device_info["name"] == "Comelit Intercom"


async def test_unavailable_without_phone(hass):
    ring = await make(hass, entry(()))
    assert not ring.available


async def test_comelit_notification_rings_once_then_ends(hass):
    ring = await make(hass, entry())
    assert ring.available
    comelit = {
        "package": "com.comelit.bigapp",
        "android.title": "Appel",
        "android.text": "Appel de Entrance",
    }
    hass.states.async_set(PHONE, "Appel de Entrance", comelit)
    await hass.async_block_till_done()
    hass.states.async_set(PHONE, "Appel de Entrance…", comelit)
    await hass.async_block_till_done()
    hass.states.async_set(PHONE, "Message", {"package": "com.whatsapp"})
    await hass.async_block_till_done()
    calls = ring._trigger_event.call_args_list
    assert [c.args[0] for c in calls] == ["ring"]
    assert calls[0].args[1]["doorbell"] == "Entrance"
    assert calls[0].args[1]["phone"] == PHONE
    hass.states.async_set(REMOVED, "Appel de Entrance", comelit)
    await hass.async_block_till_done()
    assert [c.args[0] for c in ring._trigger_event.call_args_list] == [
        "ring",
        "call_ended",
    ]


async def test_multi_phone_debounce_after_first_phone_dismisses(hass):
    ring = await make(hass, entry((PHONE, PHONE_2)))
    comelit = {
        "package": "com.comelit.bigapp",
        "android.title": "Call",
        "android.text": "Call from Entrance",
    }
    hass.states.async_set(PHONE, "Call from Entrance", comelit)
    await hass.async_block_till_done()
    hass.states.async_set(REMOVED, "Call from Entrance", comelit)
    await hass.async_block_till_done()
    # Second phone receives the same call notification 1s later after phone 1 dismissed.
    hass.states.async_set(PHONE_2, "Call from Entrance", comelit)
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


async def test_comelit_service_and_missed_call_notifications_are_ignored(hass):
    ring = await make(hass, entry())
    for text, category in (
        ("Comelit Service is running", "service"),
        ("Appel manqué de l'entrée", "call"),
        ("Missed call from Entrance", "call"),
    ):
        hass.states.async_set(
            PHONE,
            text,
            {
                "package": "com.comelit.bigapp",
                "category": category,
                "android.title": "Comelit",
                "android.text": text,
            },
        )
        await hass.async_block_till_done()
    ring._trigger_event.assert_not_called()


async def test_custom_ignored_keywords(hass):
    ring = await make(
        hass, entry(extra_options={"ignored_keywords": ["maintenance", "test"]})
    )
    hass.states.async_set(
        PHONE,
        "Maintenance alert",
        {
            "package": "com.comelit.bigapp",
            "android.title": "Comelit",
            "android.text": "Maintenance alert",
        },
    )
    await hass.async_block_till_done()
    ring._trigger_event.assert_not_called()


async def test_manual_ring_trigger_and_listener(hass):
    account = entry(())
    ring = await make(hass, account)
    assert not ring.available
    assert account.runtime_data.ring_event is ring
    seen = []
    account.runtime_data.add_ring_listener(seen.append)
    ring.trigger_manual_ring(
        title="Doorbell",
        text="Ring from Entrance",
        source="ios_shortcut",
    )
    assert ring.available
    assert len(seen) == 1
    assert seen[0]["phone"] == "ios_shortcut"
    assert seen[0]["doorbell"] == "Entrance"
    assert [c.args[0] for c in ring._trigger_event.call_args_list] == ["ring"]
