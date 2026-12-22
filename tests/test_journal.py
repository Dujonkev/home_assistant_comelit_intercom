"""Ring log: order, cap, persistence and count of the day."""

from datetime import timedelta

import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.comelit_intercom.journal import MAX_CALLS, RingJournal


@pytest.fixture
async def hass(tmp_path):
    instance = HomeAssistant(str(tmp_path))
    instance.config_entries = config_entries.ConfigEntries(instance, {})
    yield instance
    await instance.async_stop(force=True)


async def test_journal_keeps_newest_first_and_survives_restart(hass):
    journal = RingJournal(hass, "test")
    await journal.async_load()
    changes = []
    remove = journal.add_listener(lambda: changes.append(1))
    for index in range(MAX_CALLS + 5):
        journal.add({"doorbell": f"D{index}"})
    remove()
    assert len(journal.calls) == MAX_CALLS
    assert journal.calls[0]["doorbell"] == f"D{MAX_CALLS + 4}"
    assert len(changes) == MAX_CALLS + 5

    await journal.async_flush()
    again = RingJournal(hass, "test")
    await again.async_load()
    assert again.calls == journal.calls


async def test_today_ignores_older_rings(hass):
    journal = RingJournal(hass, "test")
    journal.calls = [
        {"time": dt_util.utcnow().isoformat()},
        {"time": (dt_util.utcnow() - timedelta(days=2)).isoformat()},
    ]
    assert journal.today() == 1
