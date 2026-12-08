"""Order blocks, breaker blocks and mitigation blocks.

An order block here is the last opposing candle before a displacement leg that
closes beyond it. The detector is intentionally strict: without displacement
there is no block. This keeps the chart honest instead of painting a rectangle
behind every candle.
"""

from __future__ import annotations

from typing import Sequence

from ..core.types import Candle, Trend, Zone, ZoneKind
from ..core.utils import clamp
from .displacement import Displacement
from .market_structure import MarketStructure


def _atr_at(atr_series: Sequence[float | None], index: int) -> float:
    if index < len(atr_series):
        value = atr_series[index]
        if value is not None and value > 0:
            return value
    return 0.0


def _overlaps_zone(zone: Zone, others: Sequence[Zone], threshold: float = 0.5) -> float:
    best = 0.0
    for other in others:
        if other.direction == zone.direction:
            best = max(best, zone.overlap_ratio(other))
    return best


def detect_order_blocks(
    candles: Sequence[Candle],
    atr_series: Sequence[float | None],
    structure: MarketStructure | None = None,
    *,
    timeframe: str = "4h",
    displacement_factor: float = 1.2,
    max_impulse_bars: int = 3,
    lookback: int = 300,
    existing_zones: Sequence[Zone] = (),
) -> list[Zone]:
    """Detect confirmed order blocks on closed candles.

    Confirmation requires a later bar to close beyond the candidate candle by a
    body of at least ``displacement_factor`` x ATR. Mitigation and invalidation
    are tracked afterwards. No future information is used before confirmation.
    """

    if len(candles) < 6:
        return []
    start = max(1, len(candles) - lookback)
    zones: list[Zone] = []
    for index in range(start, len(candles) - 1):
        candidate = candles[index]
        atr_value = _atr_at(atr_series, index)
        if atr_value <= 0:
            continue

        for direction in (Trend.BULLISH, Trend.BEARISH):
            if direction == Trend.BULLISH and not candidate.is_bearish:
                continue
            if direction == Trend.BEARISH and not candidate.is_bullish:
                continue

            impulse_index: int | None = None
            impulse_ratio = 0.0
            for offset in range(1, max_impulse_bars + 1):
                j = index + offset
                if j >= len(candles):
                    break
                bar = candles[j]
                impulse_atr = _atr_at(atr_series, j)
                if impulse_atr <= 0:
                    continue
                ratio = bar.body / impulse_atr
                if direction == Trend.BULLISH:
                    broke = bar.close > candidate.high
                else:
                    broke = bar.close < candidate.low
                if broke and ratio >= displacement_factor:
                    impulse_index = j
                    impulse_ratio = ratio
                    break
            if impulse_index is None:
                continue

            top = candidate.high
            bottom = candidate.low
            if top <= bottom:
                continue

            mitigated = False
            invalidated = False
            invalidated_index: int | None = None
            for k in range(impulse_index + 1, len(candles)):
                bar = candles[k]
                if direction == Trend.BULLISH:
                    if bar.low <= top:
                        mitigated = True
                    if bar.close < bottom:
                        invalidated = True
                        invalidated_index = k
                        break
                else:
                    if bar.high >= bottom:
                        mitigated = True
                    if bar.close > top:
                        invalidated = True
                        invalidated_index = k
                        break

            # Fresh blocks are more valuable; invalidated blocks are kept for
            # transparency and may later be promoted to breakers.
            freshness = 1.0 if not mitigated else (0.35 if not invalidated else 0.0)
            strength = clamp(
                0.35
                + min(0.35, impulse_ratio / 4.0)
                + 0.15 * (_overlaps_zone(
                    Zone(ZoneKind.ORDER_BLOCK, direction, top, bottom, index, candidate.open_time, timeframe),
                    existing_zones,
                ))
                + 0.15 * freshness,
                0.05,
                1.0,
            )
            zones.append(
                Zone(
                    kind=ZoneKind.ORDER_BLOCK,
                    direction=direction,
                    top=top,
                    bottom=bottom,
                    index=index,
                    time=candidate.open_time,
                    timeframe=timeframe,
                    confirmed=True,
                    mitigated=mitigated,
                    invalidated=invalidated,
                    strength=round(strength, 3),
                    meta={
                        "impulse_index": impulse_index,
                        "impulse_atr": round(impulse_ratio, 3),
                        "fresh": not mitigated,
                        "status": "invalidated" if invalidated else ("mitigated" if mitigated else "fresh"),
                        "invalidated_index": invalidated_index,
                        "source": "last opposing candle before displacement",
                    },
                )
            )
    return _dedupe(zones)


def _dedupe(zones: Sequence[Zone]) -> list[Zone]:
    """Merge near-identical blocks of the same direction, keeping the stronger."""

    kept: list[Zone] = []
    for zone in sorted(zones, key=lambda z: z.index):
        duplicate = False
        for existing in kept:
            if existing.direction != zone.direction:
                continue
            if zone.overlap_ratio(existing) > 0.6:
                if zone.strength > existing.strength:
                    kept.remove(existing)
                else:
                    duplicate = True
                break
        if not duplicate:
            kept.append(zone)
    return kept


def derive_breaker_blocks(order_blocks: Sequence[Zone], timeframe: str = "4h") -> list[Zone]:
    """Promote invalidated order blocks into breaker blocks.

    A failed bullish order block becomes resistance (bearish breaker) and a
    failed bearish block becomes support (bullish breaker). The original zone is
    preserved; the breaker is a derived, separately-labelled zone.
    """

    breakers: list[Zone] = []
    for block in order_blocks:
        if not block.invalidated:
            continue
        direction = Trend.BEARISH if block.direction == Trend.BULLISH else Trend.BULLISH
        breakers.append(
            Zone(
                kind=ZoneKind.BREAKER,
                direction=direction,
                top=block.top,
                bottom=block.bottom,
                index=block.index,
                time=block.time,
                timeframe=timeframe,
                confirmed=True,
                mitigated=False,
                invalidated=False,
                strength=round(clamp(block.strength * 0.8, 0.05, 1.0), 3),
                meta={
                    "source_zone_time": block.time,
                    "reason": "order block invalidated by a close through it; polarity flipped",
                },
            )
        )
    return breakers


def derive_mitigation_blocks(order_blocks: Sequence[Zone], timeframe: str = "4h") -> list[Zone]:
    """Label mitigated-but-respected order blocks as mitigation blocks.

    A mitigation block is where the market returns to an order block, partially
    mitigates it and then continues. It is only derived from *closed-candle*
    evidence already present in ``order_blocks``.
    """

    blocks: list[Zone] = []
    for block in order_blocks:
        if not block.mitigated or block.invalidated:
            continue
        blocks.append(
            Zone(
                kind=ZoneKind.MITIGATION_BLOCK,
                direction=block.direction,
                top=block.top,
                bottom=block.bottom,
                index=block.index,
                time=block.time,
                timeframe=timeframe,
                confirmed=True,
                mitigated=True,
                invalidated=False,
                strength=round(clamp(block.strength * 0.9, 0.05, 1.0), 3),
                meta={"source_zone_time": block.time, "reason": "mitigated order block held"},
            )
        )
    return blocks


def nearest_zone(zones: Sequence[Zone], price: float, direction: Trend | None = None) -> Zone | None:
    """Return the nearest valid zone to ``price`` (optionally filtered by bias)."""

    candidates = [
        z
        for z in zones
        if not z.invalidated and (direction is None or z.direction == direction)
    ]
    if not candidates:
        return None
    return min(candidates, key=lambda z: abs(z.mid - price))


def zone_reaction(zone: Zone, candles: Sequence[Candle], lookback: int = 3) -> tuple[bool, str]:
    """Check whether recent closed bars reacted from ``zone`` in its direction."""

    if not candles:
        return False, "no candles"
    recent = candles[-lookback:]
    touched = any(zone.bottom <= c.low <= zone.top or zone.bottom <= c.high <= zone.top for c in recent)
    if not touched:
        return False, "price has not tested the zone recently"
    if zone.direction == Trend.BULLISH:
        reacted = any(c.close > zone.top for c in recent if zone.bottom <= c.low <= zone.top)
        return reacted, "bullish rejection/close back above the block" if reacted else "touch without bullish confirmation"
    reacted = any(c.close < zone.bottom for c in recent if zone.bottom <= c.high <= zone.top)
    return reacted, "bearish rejection/close back below the block" if reacted else "touch without bearish confirmation"
