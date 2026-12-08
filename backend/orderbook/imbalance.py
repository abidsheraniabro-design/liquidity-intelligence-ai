"""Order-book imbalance and depth metrics."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from ..core.utils import clamp, median, safe_div


@dataclass(slots=True)
class ImbalanceResult:
    bid_volume: float
    ask_volume: float
    bid_notional: float
    ask_notional: float
    ratio: float | None
    imbalance: float
    bid_share_pct: float
    pressure: str
    concentration: float
    depth_levels: int

    def to_dict(self) -> dict:
        from ..core.utils import jsonable

        return jsonable(self)


def compute_imbalance(
    bids: Sequence[tuple[float, float]],
    asks: Sequence[tuple[float, float]],
) -> ImbalanceResult:
    """Compute volume- and notional-based imbalance for the supplied levels.

    ``imbalance`` is ``(bid - ask) / (bid + ask)`` in ``[-1, 1]``. Positive means
    more displayed bid liquidity. It describes *displayed* liquidity only; it is
    not executed volume and it can be pulled or spoofed.
    """

    bid_volume = sum(q for _, q in bids)
    ask_volume = sum(q for _, q in asks)
    bid_notional = sum(p * q for p, q in bids)
    ask_notional = sum(p * q for p, q in asks)
    total = bid_volume + ask_volume
    imbalance = safe_div(bid_volume - ask_volume, total, 0.0)
    ratio = safe_div(bid_volume, ask_volume, None) if ask_volume > 0 else None
    bid_share = safe_div(bid_volume, total, 0.5) * 100.0

    if imbalance > 0.15:
        pressure = "buyers"
    elif imbalance < -0.15:
        pressure = "sellers"
    else:
        pressure = "balanced"

    notionals = [p * q for p, q in list(bids) + list(asks) if q > 0]
    med = median(notionals)
    largest = max(notionals) if notionals else 0.0
    # HHI-style concentration: 1.0 means all liquidity sits on one level.
    squared = sum((n / sum(notionals)) ** 2 for n in notionals) if notionals else 0.0
    concentration = clamp(squared, 0.0, 1.0)

    return ImbalanceResult(
        bid_volume=round(bid_volume, 8),
        ask_volume=round(ask_volume, 8),
        bid_notional=round(bid_notional, 2),
        ask_notional=round(ask_notional, 2),
        ratio=round(ratio, 4) if ratio is not None else None,
        imbalance=round(imbalance, 4),
        bid_share_pct=round(bid_share, 2),
        pressure=pressure,
        concentration=round(concentration, 4),
        depth_levels=len(bids) + len(asks),
    )
