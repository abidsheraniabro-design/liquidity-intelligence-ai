"""In-process pub/sub for WebSocket clients.

Any object exposing ``async def send_json(dict)`` can subscribe. This keeps the
live engine independent of a particular web framework.
"""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from typing import Any, Awaitable, Callable

logger = logging.getLogger(__name__)

Sender = Callable[[dict[str, Any]], Awaitable[None]]


class EventBus:
    def __init__(self, recent_limit: int = 60) -> None:
        self._subscribers: dict[int, Sender] = {}
        self._lock = asyncio.Lock()
        self._recent: deque[dict[str, Any]] = deque(maxlen=recent_limit)
        self._next_id = 0
        self.published = 0

    async def subscribe(self, sender: Sender) -> int:
        async with self._lock:
            self._next_id += 1
            self._subscribers[self._next_id] = sender
            return self._next_id

    async def unsubscribe(self, token: int) -> None:
        async with self._lock:
            self._subscribers.pop(token, None)

    async def publish(self, event: dict[str, Any]) -> None:
        self._recent.append(event)
        self.published += 1
        async with self._lock:
            subscribers = list(self._subscribers.items())
        dead: list[int] = []
        for token, sender in subscribers:
            try:
                await asyncio.wait_for(sender(event), timeout=2.0)
            except Exception:
                dead.append(token)
        if dead:
            async with self._lock:
                for token in dead:
                    self._subscribers.pop(token, None)

    def recent(self, limit: int = 30) -> list[dict[str, Any]]:
        return list(self._recent)[-limit:]

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)
