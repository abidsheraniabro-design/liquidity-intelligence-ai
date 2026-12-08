"""Exchange adapter interface and shared HTTP/retry behaviour."""

from __future__ import annotations

import asyncio
import logging
from abc import ABC, abstractmethod
from typing import Any, Sequence

import httpx

from ..config import ExchangeConfig, Settings
from ..core.errors import ExchangeError
from ..core.types import Candle
from ..core.timeframes import normalize_timeframe

logger = logging.getLogger(__name__)

#: Canonical timeframe -> exchange-specific interval string.
INTERVAL_MAP: dict[str, dict[str, str]] = {
    "binance": {
        "1m": "1m", "3m": "3m", "5m": "5m", "15m": "15m", "30m": "30m",
        "1h": "1h", "2h": "2h", "4h": "4h", "6h": "6h", "8h": "8h",
        "12h": "12h", "1d": "1d", "3d": "3d", "1w": "1w",
    },
    "bybit": {
        "1m": "1", "3m": "3", "5m": "5", "15m": "15", "30m": "30",
        "1h": "60", "2h": "120", "4h": "240", "6h": "360", "12h": "720",
        "1d": "D", "1w": "W",
    },
    "okx": {
        "1m": "1m", "3m": "3m", "5m": "5m", "15m": "15m", "30m": "30m",
        "1h": "1H", "2h": "2H", "4h": "4H", "6h": "6H", "12h": "12H",
        "1d": "1D", "1w": "1W",
    },
}


class BaseExchange(ABC):
    """Common HTTP client with bounded retries and rate-limit awareness."""

    name: str = "base"

    def __init__(self, config: ExchangeConfig | None = None) -> None:
        self.config = config or ExchangeConfig()
        self._client: httpx.AsyncClient | None = None
        self._client_loop: object | None = None

    # ------------------------------------------------------------------ #
    # Transport
    # ------------------------------------------------------------------ #
    async def client(self) -> httpx.AsyncClient:
        import asyncio

        loop = asyncio.get_running_loop()
        if self._client is None or self._client.is_closed or self._client_loop is not loop:
            if self._client is not None and not self._client.is_closed:
                try:
                    await self._client.aclose()
                except Exception:
                    pass
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(self.config.request_timeout_s),
                headers={"User-Agent": "liquidity-intelligence-ai/0.1"},
                follow_redirects=True,
            )
            self._client_loop = loop
        return self._client

    async def close(self) -> None:
        if self._client is not None and not self._client.is_closed:
            await self._client.aclose()
        self._client = None

    async def _get(
        self,
        url: str,
        params: dict[str, Any] | None = None,
        *,
        base: str | None = None,
    ) -> httpx.Response:
        client = await self.client()
        target = f"{base or ''}{url}"
        last_error: Exception | None = None
        for attempt in range(self.config.max_retries + 1):
            try:
                response = await client.get(target, params=params)
                if response.status_code in (418, 429):
                    retry_after = response.headers.get("Retry-After")
                    delay = float(retry_after) if retry_after else self.config.backoff_base_s * (2 ** attempt)
                    logger.warning("%s rate limited on %s; sleeping %.2fs", self.name, url, delay)
                    await asyncio.sleep(min(delay, 30.0))
                    continue
                if response.status_code >= 500:
                    raise ExchangeError(self.name, f"server error {response.status_code}", status_code=response.status_code)
                if response.status_code >= 400:
                    raise ExchangeError(
                        self.name,
                        f"HTTP {response.status_code}: {response.text[:300]}",
                        status_code=response.status_code,
                    )
                return response
            except (httpx.HTTPError, ExchangeError) as exc:
                last_error = exc
                if attempt < self.config.max_retries:
                    delay = self.config.backoff_base_s * (2 ** attempt)
                    logger.warning("%s request failed (%s); retry %d in %.2fs", self.name, exc, attempt + 1, delay)
                    await asyncio.sleep(delay)
                    continue
                if isinstance(exc, ExchangeError):
                    raise
                raise ExchangeError(self.name, f"request failed: {exc}") from exc
        raise ExchangeError(self.name, f"request failed after retries: {last_error}")

    # ------------------------------------------------------------------ #
    # Contract
    # ------------------------------------------------------------------ #
    @abstractmethod
    async def fetch_candles(
        self,
        symbol: str,
        timeframe: str,
        *,
        limit: int = 500,
        end_time: int | None = None,
    ) -> list[Candle]:
        """Return candles oldest-first. The final candle may still be forming."""

    @abstractmethod
    async def fetch_orderbook(self, symbol: str, *, limit: int = 200) -> dict[str, Any]:
        """Return ``{bids, asks, last_update_id, seq, event_time}``."""

    @abstractmethod
    def stream_url(self, symbol: str, timeframe: str) -> str:
        """Combined public stream URL for kline + depth + trades."""

    @abstractmethod
    def parse_ws_message(self, payload: dict[str, Any], symbol: str) -> list[dict[str, Any]]:
        """Normalise a WS payload into internal events."""

    @abstractmethod
    def native_symbol(self, symbol: str) -> str:
        """Convert ``BTCUSDT`` to the exchange's symbol spelling."""

    def interval(self, timeframe: str) -> str:
        canonical = normalize_timeframe(timeframe)
        try:
            return INTERVAL_MAP[self.name][canonical]
        except KeyError as exc:
            raise ExchangeError(self.name, f"timeframe {timeframe!r} not supported") from exc

    def subscription_message(self, symbol: str, timeframe: str) -> dict[str, Any] | None:
        """Some exchanges need an explicit subscribe frame after connecting."""

        return None

    async def fetch_recent_trades(self, symbol: str, *, limit: int = 500) -> list[dict[str, Any]]:
        """Optional seed for the order-flow engine; empty when unsupported."""

        return []

    async def fetch_ticker(self, symbol: str) -> dict[str, Any]:
        """Optional 24h ticker summary used by the watchlist."""

        return {}


def build_exchange(settings: Settings) -> BaseExchange:
    """Factory returning the configured adapter."""

    from .binance import BinanceExchange
    from .bybit import BybitExchange
    from .okx import OkxExchange

    mapping = {"binance": BinanceExchange, "bybit": BybitExchange, "okx": OkxExchange}
    try:
        cls = mapping[settings.exchange]
    except KeyError as exc:
        raise ExchangeError(settings.exchange, "unsupported exchange") from exc
    return cls(settings.exchanges)


def sort_candles(candles: Sequence[Candle]) -> list[Candle]:
    return sorted(candles, key=lambda c: c.open_time)
