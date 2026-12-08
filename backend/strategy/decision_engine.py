"""AI trade decision engine (rule-based core with explainable output).

The engine is intentionally conservative. It returns ``WAIT`` whenever a
mandatory condition is missing and never turns a weighted score into a claimed
win probability.
"""

from __future__ import annotations

import uuid

from ..config import Settings
from ..core.types import (
    Signal,
    SignalDirection,
    Trend,
    ZoneKind,
)
from ..core.utils import now_ms, safe_div
from ..risk.position_sizing import calculate_position_size
from ..risk.limits import RiskGuard
from .context import AnalysisContext
from .scoring import ScoreResult, score_setup
from .trade_plan import build_trade_plan


def _grade(score: float, min_score: float) -> str:
    if score >= 85:
        return "A"
    if score >= 75:
        return "B"
    if score >= min_score:
        return "C"
    return "D"


def _setup_type(ctx: AnalysisContext, direction: Trend) -> str:
    kinds: list[str] = []
    for zone in ctx.zones(direction=direction):
        if zone.contains(ctx.price):
            if zone.kind == ZoneKind.ORDER_BLOCK:
                kinds.append("order-block")
            elif zone.kind == ZoneKind.FVG:
                kinds.append("FVG")
            elif zone.kind == ZoneKind.BREAKER:
                kinds.append("breaker")
            elif zone.kind == ZoneKind.MITIGATION_BLOCK:
                kinds.append("mitigation-block")
    unique = list(dict.fromkeys(kinds))
    sweep = any(s.direction == direction and s.reversed for s in ctx.sweeps)
    prefix = "liquidity-sweep reversal" if sweep else "continuation"
    if unique:
        return f"{prefix} · {'+'.join(unique)} retest"
    return f"{prefix} · structural pullback"


def _explanation(
    ctx: AnalysisContext,
    direction: Trend | None,
    score: ScoreResult | None,
    blockers: list[str],
) -> str:
    bias = ctx.structure.trend.value
    if direction is None:
        return (
            f"4H bias is unclear ({bias}). {ctx.structure.bias_reason} "
            "NO TRADE — WAIT FOR CONFIRMATION."
        )
    if blockers:
        return (
            f"4H bias is {bias}; candidate {direction.value.upper()} is not confirmed. "
            f"Blocking conditions: {'; '.join(blockers)}. "
            "NO TRADE — WAIT FOR CONFIRMATION."
        )
    assert score is not None
    return (
        f"4H bias is {bias}. Rule-based score {score.score:.1f}/100 with "
        f"{score.confirmations} core confluences and {score.coverage:.0%} data coverage. "
        f"{ctx.structure.bias_reason} The score is a weighted checklist, not a probability."
    )


def decide(
    ctx: AnalysisContext,
    settings: Settings,
    *,
    risk_guard: RiskGuard | None = None,
    risk_decision=None,
) -> Signal:
    """Produce the final LONG/SHORT/WAIT signal for one context."""

    timestamp = now_ms()
    direction_enum = SignalDirection.WAIT
    blockers: list[str] = []
    factors: list = []
    score_result: ScoreResult | None = None
    plan = None
    direction: Trend | None = None

    quality = ctx.data_quality
    if quality.closed_count < 50:
        blockers.append("fewer than 50 closed 4H candles")
    if ctx.structure.trend == Trend.RANGE:
        blockers.append("4H structure is ranging/transitional")
    else:
        direction = Trend.BULLISH if ctx.structure.trend == Trend.BULLISH else Trend.BEARISH
        plan = build_trade_plan(
            ctx,
            direction,
            risk=settings.risk,
            scoring=settings.scoring,
        )
        score_result = score_setup(
            ctx,
            direction,
            plan,
            weights=settings.scoring.weights,
            orderbook_config=settings.orderbook,
            min_rr=max(settings.scoring.min_rr, settings.risk.min_risk_reward),
        )
        factors = score_result.factors

        if plan is None:
            blockers.append("no structural entry zone with a logical liquidity target")
        if score_result.confirmations < settings.scoring.min_confirmations:
            blockers.append(
                f"only {score_result.confirmations} core confirmations "
                f"(need {settings.scoring.min_confirmations}: order block / sweep / FVG)"
            )
        if score_result.score < settings.scoring.min_score:
            blockers.append(
                f"score {score_result.score:.1f} below minimum {settings.scoring.min_score:.1f}"
            )
        if score_result.coverage < settings.scoring.min_coverage:
            blockers.append(
                f"data coverage {score_result.coverage:.0%} below minimum "
                f"{settings.scoring.min_coverage:.0%}"
            )

        metrics = ctx.orderbook
        if settings.scoring.require_orderbook_for_entry and (
            metrics is None or metrics.status != "live"
        ):
            blockers.append("order book is required but unavailable/stale")
        if metrics is not None and metrics.status == "live" and metrics.spread_bps is not None:
            if metrics.spread_bps > settings.risk.max_spread_bps:
                blockers.append(
                    f"spread {metrics.spread_bps:.1f} bps above maximum "
                    f"{settings.risk.max_spread_bps:.1f} bps"
                )
        elif metrics is not None and metrics.status == "stale":
            ctx.notes.append("order book is stale; depth factors are excluded")

        if risk_decision is not None and not risk_decision.allowed:
            # Portfolio/exposure limits are execution constraints. Only account
            # drawdown and market-quality limits invalidate the *analysis*; the
            # rest are reported in data_quality.risk for the execution layer.
            for reason in risk_decision.reasons:
                if "loss limit" in reason or "spread" in reason:
                    blockers.append(reason)

    if not blockers and direction is not None:
        direction_enum = (
            SignalDirection.LONG if direction == Trend.BULLISH else SignalDirection.SHORT
        )

    passed_conditions = score_result.passed if score_result else []
    failed_conditions = list(score_result.failed) if score_result else []
    failed_conditions.extend(f"blocker: {b}" for b in blockers)

    invalidation = list(plan.invalidation) if plan else []
    if not invalidation:
        invalidation = [
            "No active setup. A new 4H BOS/CHoCH plus a structural retest is required.",
        ]

    data_quality = {
        **quality.to_dict(),
        "score_coverage": score_result.coverage if score_result else 0.0,
        "orderbook_status": ctx.orderbook.status if ctx.orderbook else "unavailable",
        "orderbook_sequence_ok": ctx.orderbook.sequence_ok if ctx.orderbook else False,
        "orderflow_available": bool(ctx.orderflow and ctx.orderflow.available),
        "multi_timeframe": [view.to_dict() for view in ctx.multi_timeframe],
        "blockers": blockers,
        "risk": risk_decision.to_dict() if risk_decision is not None else None,
    }

    setup = _setup_type(ctx, direction) if direction is not None else "none"
    explanation = _explanation(ctx, direction, score_result, blockers)

    signal = Signal(
        id=(
            str(uuid.uuid4())
            if direction_enum in (SignalDirection.LONG, SignalDirection.SHORT)
            else f"{ctx.symbol}-{ctx.timeframe}-wait-{ctx.candles[-1].open_time if ctx.candles else 0}"
        ),
        symbol=ctx.symbol,
        exchange=ctx.exchange,
        timeframe=ctx.timeframe,
        direction=direction_enum,
        score=score_result.score if score_result else 0.0,
        grade=_grade(score_result.score, settings.scoring.min_score) if score_result else "—",
        timestamp=timestamp,
        bias=ctx.structure.trend,
        bias_reason=ctx.structure.bias_reason,
        setup_type=setup,
        plan=plan if direction_enum in (SignalDirection.LONG, SignalDirection.SHORT) else None,
        coverage=score_result.coverage if score_result else 0.0,
        factors=factors,
        passed_conditions=passed_conditions,
        failed_conditions=failed_conditions,
        invalidation=invalidation,
        explanation=explanation,
        data_quality=data_quality,
        provisional=bool(ctx.forming is not None),
    )
    if direction_enum == SignalDirection.WAIT:
        signal.plan = None
        signal.explanation = explanation
    return signal


def position_size_preview(ctx: AnalysisContext, signal: Signal, settings: Settings) -> dict | None:
    """Helper for the API: exposes sizing math for an active plan."""

    if signal.plan is None:
        return None
    try:
        size = calculate_position_size(
            entry=signal.plan.entry_reference,
            stop_loss=signal.plan.stop_loss,
            direction=signal.direction.value,
            equity=settings.risk.account_equity,
            risk_pct=settings.risk.risk_per_trade_pct,
            config=settings.risk,
        )
        return size.to_dict()
    except Exception as exc:  # surfaced to the caller, never hidden
        return {"error": str(exc)}
