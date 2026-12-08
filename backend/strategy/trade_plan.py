"""Entry, stop-loss, take-profit and position-size construction.

Every price in the plan is derived from structural levels (zones, swings, pools)
and volatility. The engine prefers to return ``None`` (no plan) over inventing a
target when no logical liquidity exists.
"""

from __future__ import annotations

from ..config import RiskConfig, ScoringConfig
from ..core.errors import RiskLimitError
from ..core.types import (
    LiquidityPool,
    PoolSide,
    SignalDirection,
    TakeProfit,
    TradePlan,
    Trend,
    Zone,
    ZoneKind,
)
from ..core.utils import clamp, safe_div
from ..risk.position_sizing import calculate_position_size
from ..smc.liquidity_pools import nearest_pool
from .context import AnalysisContext

#: How far (in ATR) price may be from a zone for a limit-retest plan to exist.
MAX_ZONE_DISTANCE_ATR = 3.0
#: A stop closer than this is inside 4H noise and gets widened; farther than the
#: maximum is rejected because the resulting targets would be unreachable.
MIN_STOP_ATR = 1.0
MAX_STOP_ATR = 3.0


def _direction_enum(direction: Trend) -> SignalDirection:
    return SignalDirection.LONG if direction == Trend.BULLISH else SignalDirection.SHORT


def _valid_entry_zones(ctx: AnalysisContext, direction: Trend) -> list[Zone]:
    zones: list[Zone] = []
    for zone in ctx.zones(direction=direction):
        if zone.kind in (ZoneKind.ORDER_BLOCK, ZoneKind.FVG, ZoneKind.BREAKER, ZoneKind.MITIGATION_BLOCK):
            if zone.confirmed and not zone.invalidated:
                zones.append(zone)
    return zones


def _pick_entry_zone(ctx: AnalysisContext, direction: Trend) -> Zone | None:
    price = ctx.price
    atr = max(ctx.atr, price * 0.0005)
    candidates = _valid_entry_zones(ctx, direction)
    if not candidates:
        return None

    def score(zone: Zone) -> float:
        if direction == Trend.BULLISH:
            distance = price - zone.top if price > zone.top else 0.0
            if price < zone.bottom:  # price already below a demand zone
                return -1.0
        else:
            distance = zone.bottom - price if price < zone.bottom else 0.0
            if price > zone.top:  # price already above a supply zone
                return -1.0
        if distance > MAX_ZONE_DISTANCE_ATR * atr:
            return -1.0
        proximity = 1.0 - distance / (MAX_ZONE_DISTANCE_ATR * atr)
        return zone.strength * 0.6 + proximity * 0.4

    ranked = sorted(((score(z), z) for z in candidates), key=lambda item: item[0], reverse=True)
    if not ranked or ranked[0][0] < 0:
        return None
    return ranked[0][1]


def _merge_confluence(ctx: AnalysisContext, primary: Zone, direction: Trend) -> tuple[float, float, list[str]]:
    """Merge overlapping OB/FVG zones into one entry band when they agree."""

    bottoms = [primary.bottom]
    tops = [primary.top]
    sources = [f"{primary.kind.value} @ {primary.bottom:g}–{primary.top:g}"]
    for zone in ctx.zones(direction=direction):
        if zone is primary or zone.kind == primary.kind:
            continue
        if zone.kind not in (ZoneKind.ORDER_BLOCK, ZoneKind.FVG):
            continue
        if primary.overlap_ratio(zone) >= 0.3:
            bottoms.append(zone.bottom)
            tops.append(zone.top)
            sources.append(f"{zone.kind.value} confluence")
    low, high = min(bottoms), max(tops)
    # A zone wider than 1.75 ATR is too imprecise for a tight invalidation.
    atr = max(ctx.atr, primary.mid * 0.0005)
    if high - low > 1.75 * atr:
        return primary.bottom, primary.top, [sources[0]]
    return low, high, sources


def _pick_targets(
    ctx: AnalysisContext,
    direction: Trend,
    entry: float,
    risk: float,
    min_rr: float,
) -> list[TakeProfit] | None:
    side = PoolSide.BUY_SIDE if direction == Trend.BULLISH else PoolSide.SELL_SIDE
    pools = [
        pool
        for pool in ctx.pools
        if pool.side == side
        and not pool.swept
        and "broken_index" not in pool.meta
        and (pool.price > entry if direction == Trend.BULLISH else pool.price < entry)
    ]
    pools.sort(key=lambda p: p.price, reverse=(direction == Trend.BEARISH))
    atr = max(ctx.atr, entry * 0.0005)

    candidates: list[tuple[float, LiquidityPool]] = []
    for pool in pools:
        if candidates and abs(pool.price - candidates[-1][0]) < 0.15 * atr:
            continue
        candidates.append((pool.price, pool))

    selected: list[TakeProfit] = []
    for price, pool in candidates:
        reward = abs(price - entry)
        rr = safe_div(reward, risk, 0.0)
        if rr < min_rr:
            continue
        selected.append(
            TakeProfit(
                label=f"TP{len(selected) + 1}",
                price=price,
                rr=round(rr, 2),
                source=_pool_label(pool),
                allocation=(0.5, 0.3, 0.2)[min(len(selected), 2)],
            )
        )
        if len(selected) == 3:
            break

    if not selected:
        return None

    # Fill missing targets with clearly-labelled measured extensions. They are
    # never presented as liquidity pools.
    while len(selected) < 3:
        last_price = selected[-1].price
        step = max(abs(last_price - entry) * 0.5, risk * 1.5)
        extended = last_price + step if direction == Trend.BULLISH else last_price - step
        selected.append(
            TakeProfit(
                label=f"TP{len(selected) + 1}",
                price=extended,
                rr=round(safe_div(abs(extended - entry), risk, 0.0), 2),
                source="measured extension (not a liquidity pool)",
                allocation=0.2,
            )
        )

    # Re-normalise allocations in case selection was partial.
    total = sum(tp.allocation for tp in selected)
    if total > 0:
        for tp in selected:
            tp.allocation = round(tp.allocation / total, 4)
    return selected[:3]


def _pool_label(pool: LiquidityPool) -> str:
    labels = {
        "equal_highs": "equal-highs liquidity",
        "equal_lows": "equal-lows liquidity",
        "swing_high": "swing-high liquidity",
        "swing_low": "swing-low liquidity",
        "previous_day_high": "previous day high",
        "previous_day_low": "previous day low",
        "previous_week_high": "previous week high",
        "previous_week_low": "previous week low",
    }
    return labels.get(pool.kind.value, pool.kind.value.replace("_", " "))


def build_trade_plan(
    ctx: AnalysisContext,
    direction: Trend,
    *,
    risk: RiskConfig,
    scoring: ScoringConfig,
) -> TradePlan | None:
    """Construct an explainable limit/stop/target plan, or ``None`` if invalid."""

    if direction == Trend.RANGE:
        return None
    price = ctx.price
    zone = _pick_entry_zone(ctx, direction)
    if zone is None:
        return None

    entry_low, entry_high, sources = _merge_confluence(ctx, zone, direction)
    atr = max(ctx.atr, price * 0.0005)

    if direction == Trend.BULLISH:
        entry_reference = min(price, entry_high) if price >= entry_low else entry_low
        if entry_reference > entry_high:
            entry_reference = entry_high
        structural_stop = min(zone.bottom, entry_low)
        swing = ctx.structure.last_swing_low
        if swing is not None and swing.price < structural_stop and entry_reference - swing.price <= 2.0 * atr:
            structural_stop = swing.price
        for sweep in ctx.sweeps:
            if sweep.direction == Trend.BULLISH and sweep.extreme < structural_stop:
                structural_stop = sweep.extreme
        buffer = max(0.25 * atr, entry_reference * 0.0005)
        stop_loss = structural_stop - buffer
    else:
        entry_reference = max(price, entry_low) if price <= entry_high else entry_high
        if entry_reference < entry_low:
            entry_reference = entry_low
        structural_stop = max(zone.top, entry_high)
        swing = ctx.structure.last_swing_high
        if swing is not None and swing.price > structural_stop and swing.price - entry_reference <= 2.0 * atr:
            structural_stop = swing.price
        for sweep in ctx.sweeps:
            if sweep.direction == Trend.BEARISH and sweep.extreme > structural_stop:
                structural_stop = sweep.extreme
        buffer = max(0.25 * atr, entry_reference * 0.0005)
        stop_loss = structural_stop + buffer

    risk_per_unit = abs(entry_reference - stop_loss)
    if risk_per_unit < MIN_STOP_ATR * atr:
        # A stop inside normal 4H noise is not an invalidation, it is a donation:
        # widen it to a volatility-respecting distance instead of pretending the
        # setup has a tighter stop than the market supports.
        stop_loss = (
            entry_reference - MIN_STOP_ATR * atr
            if direction == Trend.BULLISH
            else entry_reference + MIN_STOP_ATR * atr
        )
        risk_per_unit = abs(entry_reference - stop_loss)
    if risk_per_unit > MAX_STOP_ATR * atr:
        # Never pull a structural stop closer; refuse plans whose invalidation is
        # too far for any realistic target.
        return None
    if risk_per_unit <= 0:
        return None

    targets = _pick_targets(
        ctx,
        direction,
        entry_reference,
        risk_per_unit,
        max(scoring.min_rr, risk.min_risk_reward),
    )
    if not targets:
        return None

    rr = safe_div(abs(targets[0].price - entry_reference), risk_per_unit, 0.0)
    if rr < max(scoring.min_rr, risk.min_risk_reward):
        return None

    plan = TradePlan(
        direction=_direction_enum(direction),
        entry_low=round(entry_low, 8),
        entry_high=round(entry_high, 8),
        entry_reference=round(entry_reference, 8),
        stop_loss=round(stop_loss, 8),
        take_profits=targets,
        risk_reward=round(rr, 2),
        risk_per_unit=round(risk_per_unit, 8),
    )

    try:
        size = calculate_position_size(
            entry=entry_reference,
            stop_loss=stop_loss,
            direction=plan.direction.value,
            equity=risk.account_equity,
            risk_pct=min(risk.risk_per_trade_pct, risk.max_risk_per_trade_pct),
            config=risk,
            maker_entry=True,
            enforce_min_rr=scoring.min_rr,
            take_profit=targets[0].price,
        )
        plan.position_size = round(size.position_size, 8)
        plan.position_notional = size.notional
        plan.risk_amount = size.risk_amount
        plan.risk_pct = size.risk_pct
        plan.fees_estimate = size.fee_estimate
        plan.slippage_estimate = size.slippage_estimate
        plan.liquidation_price = size.liquidation_price
        plan.liquidation_distance_pct = size.liquidation_distance_pct
        plan.notes.extend(size.warnings)
    except RiskLimitError as exc:
        plan.notes.append(f"position size unavailable: {exc}")
        plan.position_size = 0.0

    plan.notes.extend(sources)
    plan.notes.append(
        f"zone width {entry_high - entry_low:.2f} ({safe_div(entry_high - entry_low, atr, 0.0):.2f} ATR)"
    )

    invalidation_side = "below" if direction == Trend.BULLISH else "above"
    plan.invalidation = [
        f"4H close {invalidation_side} {stop_loss:g} invalidates the setup.",
        (
            f"A confirmed 4H CHoCH against the position invalidates the structural thesis."
        ),
        "A stale order book or spread above the configured maximum cancels an unfilled limit order.",
    ]
    plan.management = [
        "Risk no more than the configured percentage; the stop is structural, not cosmetic.",
        f"Take {targets[0].allocation:.0%} at TP1, {targets[1].allocation:.0%} at TP2, trail the remainder.",
        "Move the stop to break-even only after TP1 is filled.",
        "Trail behind confirmed 4H swing points; never move the stop farther away.",
        "Exit on a confirmed 4H CHoCH against the position.",
    ]
    return plan


def plan_from_context(
    ctx: AnalysisContext,
    direction: Trend,
    risk: RiskConfig,
    scoring: ScoringConfig,
) -> TradePlan | None:
    """Backwards-friendly alias used by the pipeline/tests."""

    return build_trade_plan(ctx, direction, risk=risk, scoring=scoring)
