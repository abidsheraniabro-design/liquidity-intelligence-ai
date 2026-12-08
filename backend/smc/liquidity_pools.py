"""Liquidity-pool mapping: equal highs/lows, session extremes, sweeps.

Pools are *estimates* of where resting orders may sit. They are derived only
from candle structure and prior session ranges. The platform never claims to see
actual stop orders or institutional intent.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from ..core.types import (
    Candle,
    LiquidityPool,
    PoolKind,
    PoolSide,
    Swing,
    SwingKind,
    Trend,
)
from ..core.utils import clamp, mean, safe_div
from .swings import find_swings

DAY_MS = 86_400_000
WEEK_MS = 604_800_000
# 1970-01-01 was a Thursday; shift so weekly buckets start on Monday 00:00 UTC.
WEEK_OFFSET_MS = 4 * DAY_MS


@dataclass(slots=True)
class LiquiditySweep:
    """A wick through a pool that closed back inside it."""

    pool: LiquidityPool
    index: int
    time: int
    extreme: float
    close: float
    direction: Trend          # direction of the *potential reversal*
    kind: str                 # sweep / failed_breakout
    strength: float
    reversed: bool = False
    detail: str = ""

    def to_dict(self) -> dict:
        from ..core.utils import jsonable

        return jsonable(self)


def _session_extreme(
    candles: Sequence[Candle],
    period_ms: int,
    offset_ms: int = 0,
) -> tuple[float, float, int, int] | None:
    """High/low of the most recent *completed* period excluding the current one."""

    if not candles:
        return None
    current_bucket = (candles[-1].open_time - offset_ms) // period_ms
    groups: dict[int, list[Candle]] = {}
    for candle in candles:
        bucket = (candle.open_time - offset_ms) // period_ms
        groups.setdefault(bucket, []).append(candle)
    completed = [b for b in groups if b < current_bucket]
    if not completed:
        return None
    bucket = max(completed)
    bars = groups[bucket]
    high = max(c.high for c in bars)
    low = min(c.low for c in bars)
    last_bar = bars[-1]
    last_index = candles.index(last_bar)
    return high, low, last_index, len(bars)


def _cluster_levels(
    level_items: Sequence[tuple[int, float, int]],
    tolerance: float,
    *,
    side: PoolSide,
    timeframe: str,
    atr: float,
) -> list[LiquidityPool]:
    """Cluster ``(index, price, time)`` levels that are within ``tolerance``."""

    pools: list[LiquidityPool] = []
    remaining = sorted(level_items, key=lambda item: item[1])
    used: set[int] = set()
    for pos, (index, price, time) in enumerate(remaining):
        if pos in used:
            continue
        cluster = [(index, price, time)]
        for other_pos in range(pos + 1, len(remaining)):
            if other_pos in used:
                continue
            oi, op, ot = remaining[other_pos]
            if abs(op - price) <= tolerance:
                cluster.append((oi, op, ot))
                used.add(other_pos)
            elif op - price > tolerance:
                break
        if len(cluster) < 2:
            continue
        prices = [p for _, p, _ in cluster]
        low, high = min(prices), max(prices)
        last = max(cluster, key=lambda item: item[0])
        pools.append(
            LiquidityPool(
                side=side,
                kind=PoolKind.EQUAL_HIGHS if side == PoolSide.BUY_SIDE else PoolKind.EQUAL_LOWS,
                price=high if side == PoolSide.BUY_SIDE else low,
                low=low,
                high=high,
                index=last[0],
                time=last[2],
                touches=len(cluster),
                timeframe=timeframe,
                meta={
                    "tolerance": round(tolerance, 6),
                    "equal_level_tolerance_atr": round(safe_div(tolerance, atr, 0.0), 3),
                    "cluster_prices": [round(p, 8) for p in prices],
                },
            )
        )
    return pools


def detect_liquidity_pools(
    candles: Sequence[Candle],
    *,
    timeframe: str = "4h",
    atr: float = 0.0,
    tolerance_pct: float = 0.0008,
    recent_swings: int = 3,
    internal_lookback: int = 80,
) -> list[LiquidityPool]:
    """Map buy-side and sell-side liquidity pools.

    Includes equal highs/lows, recent individual swing highs/lows, previous day
    and previous week extremes, and flags whether each pool is internal (inside
    the working range) or external.
    """

    if len(candles) < 10:
        return []
    price = candles[-1].close
    tolerance = max(price * tolerance_pct, atr * 0.15 if atr > 0 else 0.0)
    if tolerance <= 0:
        tolerance = price * tolerance_pct

    swings = find_swings(candles, left=2, right=2)
    highs = [(s.index, s.price, s.time) for s in swings if s.kind == SwingKind.HIGH]
    lows = [(s.index, s.price, s.time) for s in swings if s.kind == SwingKind.LOW]

    pools: list[LiquidityPool] = []
    pools.extend(
        _cluster_levels(highs, tolerance, side=PoolSide.BUY_SIDE, timeframe=timeframe, atr=atr)
    )
    pools.extend(
        _cluster_levels(lows, tolerance, side=PoolSide.SELL_SIDE, timeframe=timeframe, atr=atr)
    )

    # Individual recent swings (skip ones already inside an equal-level cluster).
    recent_highs = [s for s in swings if s.kind == SwingKind.HIGH][-recent_swings:]
    recent_lows = [s for s in swings if s.kind == SwingKind.LOW][-recent_swings:]
    for swing in recent_highs:
        if not any(pool.low <= swing.price <= pool.high and pool.kind == PoolKind.EQUAL_HIGHS for pool in pools):
            pools.append(
                LiquidityPool(
                    side=PoolSide.BUY_SIDE,
                    kind=PoolKind.SWING_HIGH,
                    price=swing.price,
                    low=swing.price,
                    high=swing.price,
                    index=swing.index,
                    time=swing.time,
                    timeframe=timeframe,
                    meta={"source": "swing high"},
                )
            )
    for swing in recent_lows:
        if not any(pool.low <= swing.price <= pool.high and pool.kind == PoolKind.EQUAL_LOWS for pool in pools):
            pools.append(
                LiquidityPool(
                    side=PoolSide.SELL_SIDE,
                    kind=PoolKind.SWING_LOW,
                    price=swing.price,
                    low=swing.price,
                    high=swing.price,
                    index=swing.index,
                    time=swing.time,
                    timeframe=timeframe,
                    meta={"source": "swing low"},
                )
            )

    # Previous day / week extremes.
    for period_ms, offset_ms, high_kind, low_kind, label in (
        (DAY_MS, 0, PoolKind.PDH, PoolKind.PDL, "previous day"),
        (WEEK_MS, WEEK_OFFSET_MS, PoolKind.PWH, PoolKind.PWL, "previous week"),
    ):
        extreme = _session_extreme(candles, period_ms, offset_ms)
        if not extreme:
            continue
        high, low, last_index, bars = extreme
        pools.append(
            LiquidityPool(
                side=PoolSide.BUY_SIDE,
                kind=high_kind,
                price=high,
                low=high,
                high=high,
                index=last_index,
                time=candles[last_index].open_time,
                timeframe=timeframe,
                meta={"source": f"{label} high", "bars_in_period": bars},
            )
        )
        pools.append(
            LiquidityPool(
                side=PoolSide.SELL_SIDE,
                kind=low_kind,
                price=low,
                low=low,
                high=low,
                index=last_index,
                time=candles[last_index].open_time,
                timeframe=timeframe,
                meta={"source": f"{label} low", "bars_in_period": bars},
            )
        )

    # External range from major swings; everything inside is internal liquidity.
    major = find_swings(candles[-max(internal_lookback, 40) :], left=4, right=4)
    major_highs = [s.price for s in major if s.kind == SwingKind.HIGH]
    major_lows = [s.price for s in major if s.kind == SwingKind.LOW]
    external_high = max(major_highs) if major_highs else max(c.high for c in candles[-internal_lookback:])
    external_low = min(major_lows) if major_lows else min(c.low for c in candles[-internal_lookback:])
    for pool in pools:
        inside = external_low < pool.price < external_high
        pool.internal = inside
        pool.meta["external_high"] = external_high
        pool.meta["external_low"] = external_low

    _mark_sweeps(candles, pools)
    pools.sort(key=lambda p: (p.side.value, p.price))
    return pools


def _mark_sweeps(candles: Sequence[Candle], pools: Sequence[LiquidityPool]) -> None:
    """Mark pools that have already been wicked and rejected (or broken)."""

    for pool in pools:
        for index in range(pool.index + 1, len(candles)):
            candle = candles[index]
            if pool.side == PoolSide.BUY_SIDE:
                if candle.high > pool.price:
                    if candle.close < pool.price:
                        pool.swept = True
                        pool.swept_index = index
                        pool.swept_time = candle.open_time
                    else:
                        pool.meta["broken_index"] = index
                        pool.meta["broken_time"] = candle.open_time
                    break
            else:
                if candle.low < pool.price:
                    if candle.close > pool.price:
                        pool.swept = True
                        pool.swept_index = index
                        pool.swept_time = candle.open_time
                    else:
                        pool.meta["broken_index"] = index
                        pool.meta["broken_time"] = candle.open_time
                    break


def detect_sweeps(
    candles: Sequence[Candle],
    pools: Sequence[LiquidityPool],
    *,
    atr_series: Sequence[float | None] = (),
    recent_bars: int = 5,
    confirmation_bars: int = 3,
) -> list[LiquiditySweep]:
    """Detect recent liquidity sweeps and failed breakouts.

    A sweep is a wick beyond the pool that closes back inside. ``reversed`` adds
    evidence that price subsequently closed beyond the sweep candle in the
    reversal direction.
    """

    if len(candles) < 3 or not pools:
        return []
    start = max(1, len(candles) - recent_bars)
    sweeps: list[LiquiditySweep] = []

    for index in range(start, len(candles)):
        candle = candles[index]
        atr_value = atr_series[index] if index < len(atr_series) and atr_series[index] else 0.0
        for pool in pools:
            if pool.index >= index:
                continue
            if pool.side == PoolSide.BUY_SIDE:
                if candle.high > pool.price and candle.close < pool.price:
                    wick = candle.high - pool.price
                    strength = clamp(safe_div(wick, atr_value, 0.5) if atr_value else 0.5, 0.0, 1.0)
                    reversed_ = any(
                        candles[k].close < candle.low
                        for k in range(index + 1, min(index + 1 + confirmation_bars, len(candles)))
                    )
                    sweeps.append(
                        LiquiditySweep(
                            pool=pool,
                            index=index,
                            time=candle.open_time,
                            extreme=candle.high,
                            close=candle.close,
                            direction=Trend.BEARISH,
                            kind="sweep",
                            strength=round(strength, 3),
                            reversed=reversed_,
                            detail=(
                                f"Buy-side liquidity at {pool.price:g} swept; close back below. "
                                + ("Follow-through lower." if reversed_ else "No follow-through yet.")
                            ),
                        )
                    )
            else:
                if candle.low < pool.price and candle.close > pool.price:
                    wick = pool.price - candle.low
                    strength = clamp(safe_div(wick, atr_value, 0.5) if atr_value else 0.5, 0.0, 1.0)
                    reversed_ = any(
                        candles[k].close > candle.high
                        for k in range(index + 1, min(index + 1 + confirmation_bars, len(candles)))
                    )
                    sweeps.append(
                        LiquiditySweep(
                            pool=pool,
                            index=index,
                            time=candle.open_time,
                            extreme=candle.low,
                            close=candle.close,
                            direction=Trend.BULLISH,
                            kind="sweep",
                            strength=round(strength, 3),
                            reversed=reversed_,
                            detail=(
                                f"Sell-side liquidity at {pool.price:g} swept; close back above. "
                                + ("Follow-through higher." if reversed_ else "No follow-through yet.")
                            ),
                        )
                    )
    return sweeps


def detect_failed_breakouts(
    candles: Sequence[Candle],
    pools: Sequence[LiquidityPool],
    *,
    recent_bars: int = 8,
) -> list[LiquiditySweep]:
    """Detect a close through a pool followed by a close back inside it."""

    results: list[LiquiditySweep] = []
    if len(candles) < 3:
        return results
    start = max(1, len(candles) - recent_bars - 1)
    for index in range(start, len(candles) - 1):
        first, second = candles[index], candles[index + 1]
        for pool in pools:
            if pool.index >= index:
                continue
            if pool.side == PoolSide.BUY_SIDE:
                if first.close > pool.price and second.close < pool.price:
                    results.append(
                        LiquiditySweep(
                            pool=pool,
                            index=index + 1,
                            time=second.open_time,
                            extreme=max(first.high, second.high),
                            close=second.close,
                            direction=Trend.BEARISH,
                            kind="failed_breakout",
                            strength=0.6,
                            reversed=True,
                            detail=f"Breakout above {pool.price:g} failed and closed back below.",
                        )
                    )
            else:
                if first.close < pool.price and second.close > pool.price:
                    results.append(
                        LiquiditySweep(
                            pool=pool,
                            index=index + 1,
                            time=second.open_time,
                            extreme=min(first.low, second.low),
                            close=second.close,
                            direction=Trend.BULLISH,
                            kind="failed_breakout",
                            strength=0.6,
                            reversed=True,
                            detail=f"Breakdown below {pool.price:g} failed and closed back above.",
                        )
                    )
    return results


def nearest_pool(
    pools: Sequence[LiquidityPool],
    price: float,
    side: PoolSide,
    *,
    include_swept: bool = False,
) -> LiquidityPool | None:
    """Nearest un-swept pool on ``side`` of ``price``."""

    candidates = [
        p
        for p in pools
        if p.side == side
        and (include_swept or not p.swept)
        and "broken_index" not in p.meta
        and (p.price >= price if side == PoolSide.BUY_SIDE else p.price <= price)
    ]
    if not candidates:
        return None
    return min(candidates, key=lambda p: abs(p.price - price))


def pools_between(
    pools: Sequence[LiquidityPool],
    start: float,
    end: float,
    side: PoolSide,
) -> list[LiquidityPool]:
    low, high = sorted((start, end))
    return [
        p
        for p in pools
        if p.side == side and low <= p.price <= high and not p.swept and "broken_index" not in p.meta
    ]


def find_inducement(
    pools: Sequence[LiquidityPool],
    price: float,
    target: float,
    direction: Trend,
) -> LiquidityPool | None:
    """Nearest internal pool sitting between price and an external target.

    This is presented as *possible inducement*, a structural observation, not a
    claim about intent.
    """

    side = PoolSide.BUY_SIDE if direction == Trend.BULLISH else PoolSide.SELL_SIDE
    candidates = pools_between(pools, price, target, side)
    internal = [p for p in candidates if p.internal and p.kind not in (PoolKind.PDH, PoolKind.PWH, PoolKind.PDL, PoolKind.PWL)]
    if not internal:
        return None
    return min(internal, key=lambda p: abs(p.price - price))


def average_pool_distance(pools: Sequence[LiquidityPool], price: float, side: PoolSide) -> float:
    prices = [p.price for p in pools if p.side == side]
    if not prices:
        return 0.0
    return mean([abs(p - price) for p in prices])
