"""Technical indicator implementations (pure Python)."""

from __future__ import annotations

import math
from typing import Sequence

from ..core.types import Candle
from ..core.utils import mean, safe_div, stdev


def true_range(previous_close: float, candle: Candle) -> float:
    """Wilder's true range for one candle."""

    return max(
        candle.high - candle.low,
        abs(candle.high - previous_close),
        abs(candle.low - previous_close),
    )


def atr(candles: Sequence[Candle], period: int = 14) -> list[float | None]:
    """Wilder ATR aligned with ``candles`` (``None`` until warm-up completes)."""

    if period < 1:
        raise ValueError("period must be positive")
    if not candles:
        return []

    ranges: list[float] = []
    result: list[float | None] = [None] * len(candles)
    previous_close = candles[0].close
    for index, candle in enumerate(candles):
        tr = true_range(previous_close, candle)
        previous_close = candle.close
        ranges.append(tr)
        if index + 1 < period:
            continue
        if index + 1 == period:
            result[index] = mean(ranges[:period])
        else:
            prior = result[index - 1]
            assert prior is not None
            result[index] = (prior * (period - 1) + tr) / period
    return result


def latest_atr(candles: Sequence[Candle], period: int = 14) -> float:
    """Most recent ATR, or 0.0 when there is not enough history."""

    for value in reversed(atr(candles, period)):
        if value is not None:
            return value
    return 0.0


def ema(values: Sequence[float], period: int) -> list[float]:
    """Exponential moving average seeded with an SMA."""

    if period < 1:
        raise ValueError("period must be positive")
    if not values:
        return []
    multiplier = 2.0 / (period + 1)
    result: list[float] = []
    seed = values[0]
    for index, value in enumerate(values):
        if index < period:
            seed = mean(values[: index + 1])
            result.append(seed)
        else:
            seed = (value - seed) * multiplier + seed
            result.append(seed)
    return result


def relative_volume(candles: Sequence[Candle], period: int = 20) -> float:
    """Last closed volume divided by the average of the preceding ``period``."""

    if len(candles) < 2:
        return 0.0
    window = candles[-(period + 1) : -1]
    baseline = mean([c.volume for c in window])
    return safe_div(candles[-1].volume, baseline, 0.0)


def volume_zscore(candles: Sequence[Candle], period: int = 20) -> float:
    """Z-score of the last closed volume versus its recent window."""

    if len(candles) < 3:
        return 0.0
    window = [c.volume for c in candles[-(period + 1) : -1]]
    deviation = stdev(window)
    return safe_div(candles[-1].volume - mean(window), deviation, 0.0)


def displacement_ratio(candles: Sequence[Candle], period: int = 14) -> float:
    """Body of the last candle relative to ATR (>= 1.0 suggests displacement)."""

    value = latest_atr(candles, period)
    if value <= 0 or not candles:
        return 0.0
    return candles[-1].body / value


def log_returns(candles: Sequence[Candle]) -> list[float]:
    """Close-to-close log returns."""

    returns: list[float] = []
    for previous, current in zip(candles, candles[1:]):
        if previous.close > 0 and current.close > 0:
            returns.append(math.log(current.close / previous.close))
    return returns


def realized_volatility(candles: Sequence[Candle], period: int = 30) -> float:
    """Per-bar standard deviation of log returns over the last ``period`` bars."""

    return stdev(log_returns(candles[-(period + 1) :]))


def volatility_percentile(candles: Sequence[Candle], lookback: int = 120, period: int = 14) -> float:
    """Percentile (0..1) of current ATR within recent ATR history (descriptive)."""

    values = [v for v in atr(candles, period) if v is not None]
    if len(values) < 10:
        return 0.5
    recent = values[-lookback:]
    current = recent[-1]
    return sum(1 for value in recent if value <= current) / len(recent)
