"""Fair Value Gaps (FVG) and inverse FVGs (IFVG)."""

from __future__ import annotations

from typing import Sequence

from ..core.types import Candle, Trend, Zone, ZoneKind
from ..core.utils import clamp
from .displacement import Displacement


def detect_fair_value_gaps(
    candles: Sequence[Candle],
    atr_series: Sequence[float | None],
    *,
    timeframe: str = "4h",
    min_gap_atr: float = 0.1,
    lookback: int = 300,
    displacement: Sequence[Displacement] = (),
) -> list[Zone]:
    """Detect three-candle fair value gaps on closed candles.

    A bullish FVG exists when ``low[i] > high[i-2]``; the gap is the space
    between those two prices. Detection is confirmed by the close of ``i``.
    Mitigation (price trading back into the gap) and full invalidation (a close
    through the far side) are tracked with closed bars only.
    """

    if len(candles) < 4:
        return []
    start = max(2, len(candles) - lookback)
    displacement_index = {d.index for d in displacement}
    zones: list[Zone] = []

    for index in range(start, len(candles)):
        first = candles[index - 2]
        middle = candles[index - 1]
        third = candles[index]
        atr_value = atr_series[index] if index < len(atr_series) else None
        atr_value = atr_value if atr_value and atr_value > 0 else 0.0

        bullish_gap = third.low - first.high
        bearish_gap = first.low - third.high

        if bullish_gap > 0:
            if atr_value and bullish_gap < min_gap_atr * atr_value:
                continue
            bottom, top = first.high, third.low
            direction = Trend.BULLISH
            gap = bullish_gap
        elif bearish_gap > 0:
            if atr_value and bearish_gap < min_gap_atr * atr_value:
                continue
            bottom, top = third.high, first.low
            direction = Trend.BEARISH
            gap = bearish_gap
        else:
            continue

        filled_ratio = 0.0
        mitigated = False
        invalidated = False
        invalidated_index: int | None = None
        for k in range(index + 1, len(candles)):
            bar = candles[k]
            if direction == Trend.BULLISH:
                if bar.low <= top:
                    mitigated = True
                    filled_ratio = max(filled_ratio, (top - min(bar.low, top)) / max(gap, 1e-12))
                if bar.close < bottom:
                    filled_ratio = 1.0
                    invalidated = True
                    invalidated_index = k
                    break
            else:
                if bar.high >= bottom:
                    mitigated = True
                    filled_ratio = max(filled_ratio, (max(bar.high, bottom) - bottom) / max(gap, 1e-12))
                if bar.close > top:
                    filled_ratio = 1.0
                    invalidated = True
                    invalidated_index = k
                    break

        atr_component = clamp(gap / atr_value / 2.0, 0.0, 1.0) if atr_value else 0.4
        displacement_component = 0.25 if index - 1 in displacement_index else 0.0
        freshness = 0.2 if not mitigated else (0.05 if not invalidated else 0.0)
        strength = clamp(0.3 + 0.35 * atr_component + displacement_component + freshness, 0.05, 1.0)

        zones.append(
            Zone(
                kind=ZoneKind.FVG,
                direction=direction,
                top=top,
                bottom=bottom,
                index=index,
                time=third.open_time,
                timeframe=timeframe,
                confirmed=True,
                mitigated=mitigated,
                invalidated=invalidated,
                strength=round(strength, 3),
                meta={
                    "gap": gap,
                    "gap_atr": round(gap / atr_value, 3) if atr_value else None,
                    "filled_ratio": round(min(1.0, filled_ratio), 3),
                    "displacement": index - 1 in displacement_index,
                    "status": "invalidated" if invalidated else ("mitigated" if mitigated else "fresh"),
                    "invalidated_index": invalidated_index,
                },
            )
        )
    return _dedupe(zones)


def derive_ifvgs(fvgs: Sequence[Zone], timeframe: str = "4h") -> list[Zone]:
    """Turn fully invalidated FVGs into inverse FVGs.

    The inverse gap has flipped polarity: a bullish gap that price closed below
    now acts as a bearish zone (and vice versa).
    """

    inverse: list[Zone] = []
    for gap in fvgs:
        if not gap.invalidated:
            continue
        direction = Trend.BEARISH if gap.direction == Trend.BULLISH else Trend.BULLISH
        inverse.append(
            Zone(
                kind=ZoneKind.IFVG,
                direction=direction,
                top=gap.top,
                bottom=gap.bottom,
                index=gap.index,
                time=gap.time,
                timeframe=timeframe,
                confirmed=True,
                mitigated=False,
                invalidated=False,
                strength=round(clamp(gap.strength * 0.8, 0.05, 1.0), 3),
                meta={
                    "source_zone_time": gap.time,
                    "reason": "fair value gap invalidated by a close through it; polarity flipped",
                },
            )
        )
    return inverse


def _dedupe(zones: Sequence[Zone]) -> list[Zone]:
    kept: list[Zone] = []
    for zone in zones:
        duplicate = False
        for existing in kept:
            if existing.direction == zone.direction and zone.overlap_ratio(existing) > 0.7:
                if zone.strength > existing.strength:
                    kept.remove(existing)
                else:
                    duplicate = True
                break
        if not duplicate:
            kept.append(zone)
    return kept


def active_fvgs(fvgs: Sequence[Zone], direction: Trend | None = None) -> list[Zone]:
    return [
        z
        for z in fvgs
        if not z.invalidated and (direction is None or z.direction == direction)
    ]
