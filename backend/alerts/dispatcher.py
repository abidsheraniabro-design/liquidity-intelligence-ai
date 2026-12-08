"""Alert dispatch to console, webhook and Telegram.

Secrets are read from settings and never logged. Delivery failures are contained
so a broken webhook cannot stop market analysis.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Iterable

import httpx

from ..config import AlertConfig
from ..core.types import AlertEvent
from ..core.utils import now_ms

logger = logging.getLogger(__name__)

_SEVERITY = {"info": 1, "warning": 2, "critical": 3}


class AlertDispatcher:
    def __init__(self, config: AlertConfig, *, timeout_s: float = 8.0) -> None:
        self.config = config
        self.timeout_s = timeout_s
        self._last_sent: dict[str, int] = {}

    async def dispatch(self, events: Iterable[AlertEvent]) -> None:
        if not self.config.enabled:
            return
        minimum = _SEVERITY.get(self.config.min_severity, 1)
        for event in events:
            if _SEVERITY.get(event.severity, 1) < minimum:
                continue
            key = f"{event.kind}:{event.symbol}"
            last = self._last_sent.get(key, 0)
            if now_ms() - last < self.config.cooldown_seconds * 1000:
                continue
            self._last_sent[key] = now_ms()
            logger.info("ALERT %s %s: %s", event.severity.upper(), event.symbol, event.message)
            tasks = []
            if self.config.webhook_enabled and self.config.webhook_url:
                tasks.append(self._send_webhook(event))
            if self.config.telegram_enabled and self.config.telegram_bot_token:
                tasks.append(self._send_telegram(event))
            if tasks:
                results = await asyncio.gather(*tasks, return_exceptions=True)
                for result in results:
                    if isinstance(result, Exception):
                        logger.warning("alert delivery failed: %s", result)

    async def _send_webhook(self, event: AlertEvent) -> None:
        async with httpx.AsyncClient(timeout=self.timeout_s) as client:
            response = await client.post(self.config.webhook_url, json=event.to_dict())
            response.raise_for_status()

    async def _send_telegram(self, event: AlertEvent) -> None:
        url = f"https://api.telegram.org/bot{self.config.telegram_bot_token}/sendMessage"
        text = f"*{event.kind}* · {event.symbol}\n{event.message}"
        async with httpx.AsyncClient(timeout=self.timeout_s) as client:
            response = await client.post(
                url,
                json={
                    "chat_id": self.config.telegram_chat_id,
                    "text": text,
                    "parse_mode": "Markdown",
                    "disable_web_page_preview": True,
                },
            )
            if response.status_code >= 400:
                # Avoid echoing the bot token in the error message.
                raise RuntimeError(f"telegram HTTP {response.status_code}")
