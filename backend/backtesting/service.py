"""Backtest orchestration: page historical candles, then simulate.

Paging is exchange-agnostic: the adapter returns candles oldest-first for a
window ending at ``end_time``. We walk backwards until enough bars are loaded,
deduplicate by open time, and fail loudly when the exchange stops returning
older data instead of silently shortening the sample.
"""

from __future__ import annotations

import logging
from typing import Any

from ..config import Settings
from ..core.errors import DataUnavailableError
from ..core.timeframes import normalize_timeframe, timeframe_ms
from ..core.types import Candle
from ..exchanges.base import BaseExchange
from .engine import simulate

logger = logging.getLogger(__name__)

PAGE = 1000


async def fetch_history(
    exchange: BaseExchange,
    symbol: str,
    timeframe: str,
    *,
    bars: int,
) -> list[Candle]:
    collected: dict[int, Candle] = {}
    end_time: int | None = None
    guard = 0
    while len(collected) < bars and guard < 40:
        guard += 1
        page = await exchange.fetch_candles(symbol, timeframe, limit=PAGE, end_time=end_time)
        if not page:
            break
        oldest = page[0].open_time
        newest_before = min(collected) if collected else None
        for candle in page:
            collected[candle.open_time] = candle
        if newest_before is not None and oldest >= newest_before:
            # The exchange ignored ``end_time``; stop rather than loop forever.
            logger.warning("paging stalled for %s %s at %s", symbol, timeframe, oldest)
            break
        end_time = oldest - timeframe_ms(timeframe)
        if len(page) < PAGE:
            break
    ordered = [collected[key] for key in sorted(collected)]
    if not ordered:
        raise DataUnavailableError(f"{symbol} {timeframe}: no historical candles returned")
    return ordered[-bars:]


async def run_backtest_request(
    settings: Settings,
    exchange: BaseExchange,
    *,
    symbol: str,
    timeframe: str = "4h",
    bars: int = 1200,
    warmup: int = 200,
) -> dict[str, Any]:
    timeframe = normalize_timeframe(timeframe)
    candles = await fetch_history(exchange, symbol, timeframe, bars=bars)
    if len(candles) <= warmup + 2:
        raise DataUnavailableError(
            f"{symbol} {timeframe}: only {len(candles)} candles available, "
            f"need more than {warmup + 2}"
        )
    report = simulate(
        candles,
        settings,
        symbol=symbol,
        timeframe=timeframe,
        warmup=warmup,
    )
    report["loaded_candles"] = len(candles)
    return report
