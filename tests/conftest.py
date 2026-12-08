"""Shared helpers: deterministic synthetic candles (never real market data)."""

from __future__ import annotations

import math
from typing import Sequence

from backend.core.types import Candle


def make_candle(
    index: int,
    open_: float,
    high: float,
    low: float,
    close: float,
    *,
    volume: float = 100.0,
    timeframe_ms: int = 4 * 60 * 60 * 1000,
    closed: bool = True,
) -> Candle:
    open_time = index * timeframe_ms
    return Candle(
        open_time=open_time,
        open=open_,
        high=high,
        low=low,
        close=close,
        volume=volume,
        close_time=open_time + timeframe_ms - 1,
        closed=closed,
    )


def path_candles(
    points: Sequence[float],
    *,
    bars_per_leg: int = 4,
    pad_pct: float = 0.0015,
    volume: float = 100.0,
) -> list[Candle]:
    """Interpolate a price path into flat-body candles with small wicks.

    Each waypoint is reached exactly, so fractals land on the waypoints. Wicks
    are a fixed percentage of price, which keeps swing detection stable.
    """

    if len(points) < 2:
        prices = list(points)
    else:
        prices = []
        for left, right in zip(points, points[1:]):
            steps = max(1, bars_per_leg)
            for step in range(steps):
                prices.append(left + (right - left) * step / steps)
        prices.append(points[-1])

    candles: list[Candle] = []
    for index, price in enumerate(prices):
        pad = max(price * pad_pct, 1e-9)
        candles.append(
            make_candle(
                index,
                price,
                price + pad,
                price - pad,
                price,
                volume=volume,
            )
        )
    return candles


def ohlc_candles(rows: Sequence[tuple[float, float, float, float]]) -> list[Candle]:
    """Build candles from explicit ``(open, high, low, close)`` rows."""

    candles = []
    for index, (open_, high, low, close) in enumerate(rows):
        candles.append(make_candle(index, open_, high, low, close))
    return candles


def flat_atr(candles: Sequence[Candle], value: float) -> list[float | None]:
    return [value for _ in candles]


def trend_candles(
    start: float,
    *,
    count: int = 300,
    drift: float = 0.001,
    amplitude: float = 0.02,
    period: int = 24,
    volume_base: float = 1000.0,
) -> list[Candle]:
    """Synthetic OHLC series with a deterministic drift plus oscillation."""

    candles: list[Candle] = []
    price = start
    for index in range(count):
        cycle = amplitude * math.sin(index / period * 2 * math.pi)
        open_ = price
        close = start * (1 + drift * index + cycle)
        high = max(open_, close) * 1.004
        low = min(open_, close) * 0.996
        volume = volume_base * (1 + 0.3 * math.sin(index / 11.0))
        candles.append(make_candle(index, open_, high, low, close, volume=volume))
        price = close
    return candles
