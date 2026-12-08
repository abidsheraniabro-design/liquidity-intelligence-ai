"""Confirmed swing-pivot detection.

Swings are only emitted once ``right`` subsequent closed candles exist, which is
what prevents repainting: a pivot that looks real on the latest bar is not used
until the market has actually confirmed it.
"""

from __future__ import annotations

from typing import Sequence

from ..core.types import Candle, Swing, SwingKind


def find_swings(
    candles: Sequence[Candle],
    *,
    left: int = 2,
    right: int = 2,
) -> list[Swing]:
    """Return confirmed swing highs and lows using a fractal window.

    A high pivot satisfies ``high[i] > high[i-k]`` for every left bar and
    ``high[i] >= high[i+k]`` for every right bar. Using ``>=`` on the right side
    makes the first bar of a flat top the pivot, which is useful for equal-high
    liquidity detection.
    """

    if left < 1 or right < 1:
        raise ValueError("left and right must be >= 1")
    if len(candles) < left + right + 1:
        return []

    swings: list[Swing] = []
    for index in range(left, len(candles) - right):
        candle = candles[index]
        window_left = candles[index - left : index]
        window_right = candles[index + 1 : index + 1 + right]
        is_high = all(candle.high > c.high for c in window_left) and all(
            candle.high >= c.high for c in window_right
        )
        is_low = all(candle.low < c.low for c in window_left) and all(
            candle.low <= c.low for c in window_right
        )
        if is_high:
            swings.append(
                Swing(
                    index=index,
                    price=candle.high,
                    time=candle.open_time,
                    kind=SwingKind.HIGH,
                    confirmed_index=index + right,
                )
            )
        if is_low:
            swings.append(
                Swing(
                    index=index,
                    price=candle.low,
                    time=candle.open_time,
                    kind=SwingKind.LOW,
                    confirmed_index=index + right,
                )
            )
    swings.sort(key=lambda s: (s.index, s.kind.value))
    return swings


def alternating_swings(swings: Sequence[Swing]) -> list[Swing]:
    """Collapse consecutive same-kind pivots, keeping the most extreme one."""

    result: list[Swing] = []
    for swing in sorted(swings, key=lambda s: s.index):
        if not result or result[-1].kind != swing.kind:
            result.append(swing)
            continue
        previous = result[-1]
        if swing.kind == SwingKind.HIGH and swing.price >= previous.price:
            result[-1] = swing
        elif swing.kind == SwingKind.LOW and swing.price <= previous.price:
            result[-1] = swing
    return result
