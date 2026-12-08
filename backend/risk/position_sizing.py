"""Position sizing, fee/slippage accounting and liquidation distance."""

from __future__ import annotations

from dataclasses import dataclass, field

from ..config import RiskConfig
from ..core.errors import RiskLimitError
from ..core.utils import clamp, safe_div


@dataclass(slots=True)
class PositionSize:
    risk_amount: float
    risk_pct: float
    risk_per_unit: float
    position_size: float
    notional: float
    fee_estimate: float
    slippage_estimate: float
    total_cost_estimate: float
    liquidation_price: float | None
    liquidation_distance_pct: float | None
    capped_by: str = "risk"
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        from ..core.utils import jsonable

        return jsonable(self)


def calculate_position_size(
    *,
    entry: float,
    stop_loss: float,
    direction: str,
    equity: float,
    risk_pct: float,
    config: RiskConfig,
    maker_entry: bool = False,
    enforce_min_rr: float | None = None,
    take_profit: float | None = None,
) -> PositionSize:
    """Size a position so that stop + estimated costs do not exceed risk.

    The platform never sizes from "how much margin is available"; it sizes from
    the distance to structural invalidation and the configured risk budget.
    """

    if entry <= 0 or stop_loss <= 0:
        raise RiskLimitError("entry and stop must be positive")
    if entry == stop_loss:
        raise RiskLimitError("stop-loss cannot equal entry")
    if equity <= 0:
        raise RiskLimitError("equity must be positive")

    risk_pct = min(max(risk_pct, 0.0), config.max_risk_per_trade_pct)
    if risk_pct <= 0:
        raise RiskLimitError("risk percentage must be positive")
    if risk_pct > config.risk_per_trade_pct * 1.0001:
        # Allow explicit override up to the hard maximum, but surface it.
        pass

    stop_distance = abs(entry - stop_loss)
    if stop_distance <= 0:
        raise RiskLimitError("invalid stop distance")

    warnings: list[str] = []
    if enforce_min_rr is not None and take_profit is not None:
        reward = abs(take_profit - entry)
        rr = safe_div(reward, stop_distance, 0.0)
        if rr < enforce_min_rr:
            warnings.append(
                f"reward/risk {rr:.2f} is below the configured minimum {enforce_min_rr:.2f}"
            )

    entry_fee = config.maker_fee_pct if maker_entry else config.taker_fee_pct
    exit_fee = config.taker_fee_pct
    slippage = config.slippage_bps / 10_000.0
    cost_per_unit = entry * (entry_fee + exit_fee + 2 * slippage)

    risk_amount = equity * risk_pct
    per_unit_risk = stop_distance + cost_per_unit
    position_size = safe_div(risk_amount, per_unit_risk, 0.0)

    # Cap notional (margin x leverage x configured fraction of equity).
    max_notional = equity * config.leverage * config.max_position_notional_pct
    capped_by = "risk"
    if position_size * entry > max_notional:
        position_size = max_notional / entry
        capped_by = "notional_cap"
        warnings.append("position size reduced by the configured notional cap")

    notional = position_size * entry
    fee_estimate = notional * (entry_fee + exit_fee)
    slippage_estimate = notional * 2 * slippage
    total_cost = fee_estimate + slippage_estimate

    liquidation_price = None
    liquidation_distance_pct = None
    if config.leverage > 1:
        if direction.upper() == "LONG":
            liquidation_price = entry * (1 - 1 / config.leverage)
        else:
            liquidation_price = entry * (1 + 1 / config.leverage)
        liquidation_distance_pct = abs(safe_div(entry - liquidation_price, entry, 0.0))
        if direction.upper() == "LONG" and stop_loss <= liquidation_price:
            warnings.append("stop-loss is at or beyond the estimated liquidation price")
        if direction.upper() == "SHORT" and stop_loss >= liquidation_price:
            warnings.append("stop-loss is at or beyond the estimated liquidation price")

    return PositionSize(
        risk_amount=round(risk_amount, 4),
        risk_pct=round(risk_pct, 6),
        risk_per_unit=round(per_unit_risk, 8),
        position_size=position_size,
        notional=round(notional, 4),
        fee_estimate=round(fee_estimate, 4),
        slippage_estimate=round(slippage_estimate, 4),
        total_cost_estimate=round(total_cost, 4),
        liquidation_price=round(liquidation_price, 8) if liquidation_price else None,
        liquidation_distance_pct=(
            round(liquidation_distance_pct, 6) if liquidation_distance_pct is not None else None
        ),
        capped_by=capped_by,
        warnings=warnings,
    )


def break_even_price(entry: float, fees_total: float, position_size: float) -> float:
    """Approximate break-even price including fees and slippage."""

    if position_size <= 0:
        return entry
    return entry + safe_div(fees_total, position_size, 0.0)


def funding_cost(notional: float, funding_rate: float, hours: int = 8) -> float:
    """Funding cost awareness for perpetual futures (one interval by default).

    Positive funding charges longs; negative funding charges shorts. ``hours``
    is informational; funding is applied per exchange interval.
    """

    return notional * funding_rate * max(1, hours // 8)


def liquidation_buffer_pct(entry: float, liquidation: float | None) -> float | None:
    if liquidation is None or entry <= 0:
        return None
    return round(clamp(abs(entry - liquidation) / entry, 0.0, 1.0), 6)
