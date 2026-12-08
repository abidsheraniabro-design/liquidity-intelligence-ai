"""Displacement detection.

Displacement is an energetic, one-sided move relative to recent volatility. It
is context, not a standalone entry trigger. Order blocks and fair value gaps are
derived from it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from ..core.types import Candle, Trend


@dataclass(slots=True)
class Displacement:
    index: int
    time: int
    direction: Trend
    body_atr: float
    body_ratio: float
    volume_ratio: float

    def to_dict(self) -> dict:
        from ..core.utils import jsonable

        return jsonable(self)


def detect_displacement(
    candles: Sequence[Candle],
    atr_series: Sequence[float | None],
    *,
    factor: float = 1.5,
) -> list[Displacement]:
    """Return bars whose body is at least ``factor`` x ATR and dominant in range."""

    result: list[Displacement] = []
    for index, candle in enumerate(candles):
        if candle.range <= 0:
            continue
        atr_value = atr_series[index] if index < len(atr_series) else None
        if atr_value is None or atr_value <= 0:
            continue
        body_ratio = candle.body / atr_value
        if body_ratio < factor or candle.body < 0.55 * candle.range:
            continue
        direction = Trend.BULLISH if candle.close > candle.open else Trend.BEARISH
        volume_window = [c.volume for c in candles[max(0, index - 20) : index]]
        baseline = sum(volume_window) / len(volume_window) if volume_window else 0.0
        volume_ratio = candle.volume / baseline if baseline > 0 else 0.0
        result.append(
            Displacement(
                index=index,
                time=candle.open_time,
                direction=direction,
                body_atr=round(body_ratio, 3),
                body_ratio=round(candle.body / candle.range, 3),
                volume_ratio=round(volume_ratio, 3),
            )
        )
    return result
