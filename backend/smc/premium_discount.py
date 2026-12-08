"""Premium / discount and dealing-range analysis."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from ..core.types import Candle, Trend
from .market_structure import MarketStructure


@dataclass(slots=True)
class DealingRange:
    high: float | None
    low: float | None
    equilibrium: float | None
    position: str
    position_pct: float
    ote_low: float | None = None
    ote_high: float | None = None
    premium_from: float | None = None
    discount_to: float | None = None

    def to_dict(self) -> dict:
        from ..core.utils import jsonable

        return jsonable(self)


def analyze_premium_discount(candles: Sequence[Candle], structure: MarketStructure) -> DealingRange:
    """Locate price inside the current dealing range.

    Premium is the upper half of the range (sell-side of the range), discount the
    lower half (buy-side). The OTE band is the 62–79% retracement of the range,
    reported as absolute prices and labelled descriptively only.
    """

    if not candles:
        return DealingRange(None, None, None, "unknown", 0.5)

    high = structure.range_high
    low = structure.range_low
    if high is None or low is None or high <= low:
        return DealingRange(None, None, None, "unknown", 0.5)

    close = candles[-1].close
    spread = high - low
    equilibrium = (high + low) / 2.0
    position_pct = max(0.0, min(1.0, (close - low) / spread))
    if position_pct > 0.55:
        position = "premium"
    elif position_pct < 0.45:
        position = "discount"
    else:
        position = "equilibrium"

    # 62–79% retracement measured from the range high downward.
    ote_a = high - 0.62 * spread
    ote_b = high - 0.79 * spread
    ote_low, ote_high = min(ote_a, ote_b), max(ote_a, ote_b)

    return DealingRange(
        high=high,
        low=low,
        equilibrium=equilibrium,
        position=position,
        position_pct=round(position_pct, 4),
        ote_low=ote_low,
        ote_high=ote_high,
        premium_from=equilibrium,
        discount_to=equilibrium,
    )


def aligns_with_bias(direction: Trend, dealing_range: DealingRange) -> tuple[bool, str]:
    """Check whether entry location respects the 4H bias.

    Longs are preferred in discount, shorts in premium. Equilibrium is neutral.
    """

    if direction == Trend.BULLISH:
        if dealing_range.position == "discount":
            return True, "Price is in discount, favourable for longs."
        if dealing_range.position == "premium":
            return False, "Price is in premium; chasing longs here is lower quality."
        return True, "Price is at equilibrium."
    if direction == Trend.BEARISH:
        if dealing_range.position == "premium":
            return True, "Price is in premium, favourable for shorts."
        if dealing_range.position == "discount":
            return False, "Price is in discount; chasing shorts here is lower quality."
        return True, "Price is at equilibrium."
    return False, "No directional bias to evaluate."


def in_ote(price: float, dealing_range: DealingRange) -> bool:
    if dealing_range.ote_low is None or dealing_range.ote_high is None:
        return False
    return dealing_range.ote_low <= price <= dealing_range.ote_high
