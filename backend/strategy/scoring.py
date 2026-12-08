"""Transparent, weighted scoring of a candidate setup.

The score is a rule-based aggregation of observable conditions. It is **not** a
probability, and the UI labels it as such. Missing data is reported as missing;
it is never silently replaced with a neutral or favourable value.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..config import OrderBookConfig, ScoringWeights
from ..core.types import ScoreFactor, Trend, ZoneKind
from ..core.utils import clamp, safe_div
from .context import AnalysisContext
from .trade_plan import TradePlan

#: Core confluence factors; at least ``min_confirmations`` must pass.
CONFIRMATION_KEYS = ("order_block", "liquidity_sweep", "fvg")


@dataclass(slots=True)
class ScoreResult:
    score: float
    coverage: float
    factors: list[ScoreFactor]
    confirmations: int
    passed: list[str]
    failed: list[str]

    def to_dict(self) -> dict:
        return {
            "score": self.score,
            "coverage": self.coverage,
            "confirmations": self.confirmations,
            "factors": [f.to_dict() for f in self.factors],
            "passed": list(self.passed),
            "failed": list(self.failed),
        }


def _factor(
    key: str,
    label: str,
    weight: float,
    score: float,
    detail: str,
    *,
    passed: bool | None = None,
    available: bool = True,
    required: bool = False,
) -> ScoreFactor:
    score = clamp(score, 0.0, 1.0)
    return ScoreFactor(
        key=key,
        label=label,
        weight=weight,
        score=round(score, 4),
        passed=(score >= 0.6) if passed is None else passed,
        detail=detail,
        available=available,
        required=required,
    )


def _missing(key: str, label: str, weight: float, detail: str) -> ScoreFactor:
    return ScoreFactor(
        key=key,
        label=label,
        weight=weight,
        score=0.0,
        passed=False,
        detail=detail,
        available=False,
    )


def _distance_to_zone(price: float, zone) -> float:
    if zone.contains(price):
        return 0.0
    return min(abs(price - zone.top), abs(price - zone.bottom))


def evaluate_factors(
    ctx: AnalysisContext,
    direction: Trend,
    plan: TradePlan | None,
    *,
    weights: ScoringWeights,
    orderbook_config: OrderBookConfig,
    min_rr: float = 2.0,
) -> list[ScoreFactor]:
    """Evaluate all eleven factors for one candidate direction."""

    price = ctx.price
    atr = max(ctx.atr, price * 0.0005)
    factors: list[ScoreFactor] = []

    # 1. 4H market structure -------------------------------------------- #
    aligned = ctx.structure.trend == direction
    recent_choch = ctx.structure.last_choch
    choch_aligned = recent_choch is not None and recent_choch.direction == direction and (
        len(ctx.candles) - 1 - recent_choch.index <= 10
    )
    if aligned:
        struct_score = 1.0
        detail = f"4H structure is {direction.value}: {ctx.structure.bias_reason}"
    elif choch_aligned:
        struct_score = 0.75
        detail = f"Recent 4H {recent_choch.kind} in trade direction; trend label not fully flipped yet."
    else:
        struct_score = 0.0
        detail = f"4H structure ({ctx.structure.trend.value}) does not align with {direction.value}."
    factors.append(
        _factor(
            "htf_structure",
            "4H market structure",
            weights.htf_structure,
            struct_score,
            detail,
            required=True,
        )
    )

    # 2. Order block ----------------------------------------------------- #
    obs = [
        z
        for z in ctx.order_blocks
        if z.direction == direction and not z.invalidated
    ]
    if not obs:
        factors.append(
            _factor(
                "order_block",
                "Order block reaction",
                weights.order_block,
                0.0,
                "No valid order block in the trade direction.",
            )
        )
    else:
        nearest = min(obs, key=lambda z: _distance_to_zone(price, z))
        distance = _distance_to_zone(price, nearest)
        if nearest.contains(price):
            ob_score = max(0.75, nearest.strength)
            ob_detail = f"Price is inside a fresh {direction.value} order block ({nearest.bottom:g}–{nearest.top:g})."
        elif distance <= 1.5 * atr:
            ob_score = nearest.strength * (1.0 - distance / (1.5 * atr))
            ob_detail = f"Nearest order block is {distance:.2f} away ({distance / atr:.2f} ATR)."
        else:
            ob_score = 0.0
            ob_detail = f"Nearest order block is {distance / atr:.2f} ATR away; too far to react."
        factors.append(
            _factor(
                "order_block",
                "Order block reaction",
                weights.order_block,
                ob_score,
                ob_detail,
            )
        )

    # 3. Liquidity sweep -------------------------------------------------- #
    sweeps = [s for s in ctx.sweeps if s.direction == direction]
    failed = [s for s in ctx.failed_breakouts if s.direction == direction]
    if sweeps:
        latest = max(sweeps, key=lambda s: s.index)
        sweep_score = 0.95 if latest.reversed else 0.65
        sweep_detail = latest.detail
    elif failed:
        latest = max(failed, key=lambda s: s.index)
        sweep_score = 0.85
        sweep_detail = latest.detail
    else:
        latest = None
        sweep_score = 0.0
        sweep_detail = "No recent liquidity sweep in the trade direction."
    factors.append(
        _factor(
            "liquidity_sweep",
            "Liquidity sweep confirmation",
            weights.liquidity_sweep,
            sweep_score,
            sweep_detail,
        )
    )

    # 4. CVD / aggressive flow ------------------------------------------- #
    flow = ctx.orderflow
    if flow is None or not flow.available:
        factors.append(
            _missing(
                "cvd",
                "CVD / aggressive flow",
                weights.cvd,
                "Trade stream unavailable; executed flow is not inferred from depth.",
            )
        )
    else:
        aligned_ratio = flow.buy_ratio if direction == Trend.BULLISH else 1.0 - flow.buy_ratio
        flow_score = clamp(0.5 + (aligned_ratio - 0.5) * 2.0, 0.0, 1.0)
        divergence = (
            direction == Trend.BULLISH and flow.divergence == "bearish_divergence"
        ) or (direction == Trend.BEARISH and flow.divergence == "bullish_divergence")
        if divergence:
            flow_score = clamp(flow_score - 0.25, 0.0, 1.0)
        if flow.absorption == f"{'buy' if direction == Trend.BEARISH else 'sell'}_absorption":
            flow_score = clamp(flow_score + 0.15, 0.0, 1.0)
        factors.append(
            _factor(
                "cvd",
                "CVD / aggressive flow",
                weights.cvd,
                flow_score,
                (
                    f"CVD pressure {flow.pressure}; buy ratio {flow.buy_ratio:.2f}; "
                    f"divergence {flow.divergence}; absorption {flow.absorption}."
                ),
            )
        )

    # 5. Order-book imbalance -------------------------------------------- #
    metrics = ctx.orderbook
    if metrics is None or metrics.status != "live":
        factors.append(
            _missing(
                "orderbook_imbalance",
                "Order-book imbalance",
                weights.orderbook_imbalance,
                "Live depth unavailable or stale; no imbalance is fabricated.",
            )
        )
    else:
        signed = metrics.imbalance if direction == Trend.BULLISH else -metrics.imbalance
        imbalance_score = clamp(0.5 + signed * 1.6, 0.0, 1.0)
        factors.append(
            _factor(
                "orderbook_imbalance",
                "Order-book imbalance",
                weights.orderbook_imbalance,
                imbalance_score,
                (
                    f"Displayed imbalance {metrics.imbalance:+.3f} "
                    f"({metrics.depth_imbalance_pct:.1f}% bid share); pressure {metrics.pressure}."
                ),
            )
        )

    # 6. Fair value gap --------------------------------------------------- #
    fvgs = [z for z in ctx.fvgs if z.direction == direction and not z.invalidated]
    if not fvgs:
        factors.append(
            _factor(
                "fvg",
                "Fair value gap confluence",
                weights.fvg,
                0.0,
                "No active FVG in the trade direction.",
            )
        )
    else:
        nearest = min(fvgs, key=lambda z: _distance_to_zone(price, z))
        distance = _distance_to_zone(price, nearest)
        if nearest.contains(price):
            fvg_score = max(0.7, nearest.strength)
            fvg_detail = f"Price is inside a {direction.value} FVG ({nearest.bottom:g}–{nearest.top:g})."
        elif distance <= 1.0 * atr:
            fvg_score = nearest.strength * (1.0 - distance / atr)
            fvg_detail = f"Nearest FVG sits {distance / atr:.2f} ATR away."
        else:
            fvg_score = 0.0
            fvg_detail = f"Nearest FVG is {distance / atr:.2f} ATR away."
        factors.append(
            _factor("fvg", "Fair value gap confluence", weights.fvg, fvg_score, fvg_detail)
        )

    # 7. Candlestick confirmation ---------------------------------------- #
    aligned_patterns = [p for p in ctx.patterns if p.direction == direction]
    if not aligned_patterns:
        factors.append(
            _factor(
                "candlestick",
                "Candlestick confirmation",
                weights.candlestick,
                0.0,
                "No aligned pattern on the recent closed bars.",
            )
        )
    else:
        best = max(aligned_patterns, key=lambda p: (p.index, p.strength))
        near_context = any(
            p.price_low - 0.5 * atr <= zone.mid <= p.price_high + 0.5 * atr
            for p in [best]
            for zone in ctx.zones(direction=direction)
        )
        pattern_score = clamp(best.strength + (0.15 if near_context else 0.0), 0.0, 1.0)
        factors.append(
            _factor(
                "candlestick",
                "Candlestick confirmation",
                weights.candlestick,
                pattern_score,
                f"{best.kind} at bar {best.index}; "
                + ("inside an aligned zone." if near_context else "not at a mapped zone."),
            )
        )

    # 8. Risk/reward ------------------------------------------------------ #
    if plan is None:
        factors.append(
            _factor(
                "risk_reward",
                "Risk/reward",
                weights.risk_reward,
                0.0,
                "No valid plan with a structural stop and liquidity target.",
                required=True,
            )
        )
    else:
        rr = plan.risk_reward
        rr_score = clamp(0.6 + (rr - min_rr) / (2.0 * min_rr), 0.0, 1.0) if rr >= min_rr else 0.0
        factors.append(
            _factor(
                "risk_reward",
                "Risk/reward",
                weights.risk_reward,
                rr_score,
                f"TP1 reward/risk is {rr:.2f}; entry {plan.entry_reference:g}, stop {plan.stop_loss:g}.",
                passed=rr >= min_rr,
                required=True,
            )
        )

    # 9. Volume ----------------------------------------------------------- #
    last = ctx.last_closed
    volume_aligned = last is not None and (
        (direction == Trend.BULLISH and last.is_bullish) or (direction == Trend.BEARISH and last.is_bearish)
    )
    rel = ctx.relative_volume
    volume_score = clamp((rel - 0.8) / 1.2, 0.0, 1.0)
    if not volume_aligned:
        volume_score *= 0.4
    factors.append(
        _factor(
            "volume",
            "Volume confirmation",
            weights.volume,
            volume_score,
            f"Latest closed volume is {rel:.2f}x its 20-bar average; "
            + ("candle aligns with the trade." if volume_aligned else "candle does not align."),
        )
    )

    # 10. Volatility ------------------------------------------------------ #
    percentile = ctx.volatility_percentile
    if 0.2 <= percentile <= 0.8:
        vol_score = 0.8
        vol_detail = f"ATR percentile {percentile:.2f}: healthy regime."
    elif percentile < 0.2:
        vol_score = 0.3
        vol_detail = f"ATR percentile {percentile:.2f}: compressed; breakout risk is two-sided."
    elif percentile > 0.95:
        vol_score = 0.25
        vol_detail = f"ATR percentile {percentile:.2f}: extreme; stops may suffer slippage."
    else:
        vol_score = 0.55
        vol_detail = f"ATR percentile {percentile:.2f}: elevated but tradable."
    factors.append(
        _factor("volatility", "Market volatility", weights.volatility, vol_score, vol_detail)
    )

    # 11. Liquidity wall -------------------------------------------------- #
    if metrics is None or metrics.status != "live":
        factors.append(
            _missing(
                "liquidity_wall",
                "Liquidity walls",
                weights.liquidity_wall,
                "No live wall observations available.",
            )
        )
    else:
        supportive_side = "bid" if direction == Trend.BULLISH else "ask"
        opposing_side = "ask" if direction == Trend.BULLISH else "bid"
        supportive = [
            w
            for w in metrics.walls
            if w.side == supportive_side and w.spoof_score < 0.6 and w.appearances >= 2
        ]
        opposing = [w for w in metrics.walls if w.side == opposing_side and w.spoof_score < 0.6]
        wall_score = 0.5
        wall_detail = "No persistent wall supporting the trade."
        if supportive:
            wall_score = 0.85
            wall_detail = f"{len(supportive)} persistent {supportive_side} wall(s) observed."
        if opposing:
            nearest_opposing = min(opposing, key=lambda w: abs(w.price - price))
            distance = abs(nearest_opposing.price - price)
            if distance <= 1.0 * atr:
                wall_score = clamp(wall_score - 0.35, 0.0, 1.0)
                wall_detail += f" Opposing {opposing_side} wall {distance / atr:.2f} ATR away."
        factors.append(
            _factor(
                "liquidity_wall",
                "Liquidity walls",
                weights.liquidity_wall,
                wall_score,
                wall_detail,
            )
        )

    return factors


def aggregate(factors: list[ScoreFactor]) -> tuple[float, float, int]:
    """Return ``(weighted score, coverage, confirmations)``."""

    available_weight = sum(f.weight for f in factors if f.available)
    total_weight = sum(f.weight for f in factors) or 1.0
    earned = sum(f.weight * f.score for f in factors if f.available)
    score = safe_div(earned, available_weight, 0.0) * 100.0
    coverage = safe_div(available_weight, total_weight, 0.0)
    confirmations = sum(
        1 for f in factors if f.key in CONFIRMATION_KEYS and f.passed and f.available
    )
    return round(score, 2), round(coverage, 4), confirmations


def score_setup(
    ctx: AnalysisContext,
    direction: Trend,
    plan: TradePlan | None,
    *,
    weights: ScoringWeights,
    orderbook_config: OrderBookConfig,
    min_rr: float = 2.0,
) -> ScoreResult:
    factors = evaluate_factors(
        ctx,
        direction,
        plan,
        weights=weights,
        orderbook_config=orderbook_config,
        min_rr=min_rr,
    )
    score, coverage, confirmations = aggregate(factors)
    passed = [f.label for f in factors if f.passed and f.available]
    failed = [f.label for f in factors if not f.passed]
    return ScoreResult(
        score=score,
        coverage=coverage,
        factors=factors,
        confirmations=confirmations,
        passed=passed,
        failed=failed,
    )
