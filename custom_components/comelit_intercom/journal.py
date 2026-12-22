"""Persistent log of doorbell rings, shared by the sensors and the dashboard card."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN

STORAGE_VERSION = 1
MAX_CALLS = 100
SAVE_DELAY = 5


def journal_key(entry_id: str) -> str:
    return f"{DOMAIN}.{entry_id}.calls"


class RingJournal:
    """Newest-first list of rings: time, doorbell, notification title and text."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store[list[dict[str, Any]]] = Store(
            hass, STORAGE_VERSION, journal_key(entry_id)
        )
        self.calls: list[dict[str, Any]] = []
        self._listeners: set[Callable[[], None]] = set()

    async def async_load(self) -> None:
        stored = await self._store.async_load()
        self.calls = [c for c in stored or [] if isinstance(c, dict) and c.get("time")]

    async def async_flush(self) -> None:
        await self._store.async_save(self.calls)

    @callback
    def add(self, details: dict[str, Any]) -> None:
        self.calls.insert(
            0,
            {
                "time": dt_util.utcnow().isoformat(),
                "doorbell": details.get("doorbell"),
                "title": details.get("title"),
                "text": details.get("text"),
            },
        )
        del self.calls[MAX_CALLS:]
        self._store.async_delay_save(lambda: self.calls, SAVE_DELAY)
        for listener in tuple(self._listeners):
            listener()

    def add_listener(self, listener: Callable[[], None]) -> Callable[[], None]:
        self._listeners.add(listener)
        return lambda: self._listeners.discard(listener)

    def today(self) -> int:
        """Number of rings since local midnight."""
        start = dt_util.start_of_local_day()
        return sum(
            1
            for call in self.calls
            if (when := dt_util.parse_datetime(call["time"])) and when >= start
        )
