"""Liquidity-wall detection and persistence tracking.

Walls are observable clusters of displayed size. This module never calls them
institutional orders. It tracks appearance, movement, replenishment and removal
so the dashboard can show *what the book did*, not an invented motive.
"""

from __future__ import annotations

import threading
from typing import Iterable, Sequence

from ..config import OrderBookConfig
from ..core.types import WallObservation
from ..core.utils import clamp, median, safe_div
from .spoofing_detection import spoof_score


class LiquidityWallDetector:
    """Stateful detector; feed it successive depth snapshots."""

    def __init__(self, config: OrderBookConfig | None = None) -> None:
        self.config = config or OrderBookConfig()
        self._walls: dict[tuple[str, float], WallObservation] = {}
        self._lock = threading.RLock()
        self._last_quantity: dict[tuple[str, float], float] = {}

    # ------------------------------------------------------------------ #
    # Update
    # ------------------------------------------------------------------ #
    def update(
        self,
        side: str,
        levels: Sequence[tuple[float, float]],
        *,
        timestamp: int,
    ) -> list[WallObservation]:
        """Analyse one side (``bid``/``ask``) and return active walls."""

        if not levels:
            return []
        notionals = [price * qty for price, qty in levels if qty > 0]
        baseline = median(notionals)
        if baseline <= 0:
            return []
        threshold = max(baseline * self.config.wall_multiplier, self.config.wall_min_notional)
        seen: set[tuple[str, float]] = set()

        with self._lock:
            for price, quantity in levels:
                notional = price * quantity
                if notional < threshold:
                    continue
                key = (side, price)
                seen.add(key)
                existing = self._walls.get(key)
                previous_quantity = self._last_quantity.get(key, quantity)
                if existing is None:
                    self._walls[key] = WallObservation(
                        side=side,
                        price=price,
                        quantity=quantity,
                        notional=notional,
                        first_seen=timestamp,
                        last_seen=timestamp,
                        best_quantity=quantity,
                        status="active",
                    )
                else:
                    existing.last_seen = timestamp
                    existing.appearances += 1
                    existing.quantity = quantity
                    existing.notional = notional
                    existing.best_quantity = max(existing.best_quantity, quantity)
                    existing.status = "active"
                    existing.disappeared_at = None
                    # Replenishment: size recovered after having been visibly reduced.
                    if quantity > previous_quantity * 1.15 and previous_quantity < existing.best_quantity * 0.6:
                        existing.replenishments += 1
                self._last_quantity[key] = quantity

            # Any previously-active wall not present in this snapshot has gone.
            for key, wall in list(self._walls.items()):
                if wall.side != side or key in seen or wall.status != "active":
                    continue
                wall.disappeared_at = timestamp
                wall.last_seen = timestamp
                wall.persistence_ms = max(0, timestamp - wall.first_seen)
                fill_ratio = safe_div(wall.filled_quantity, wall.quantity, 0.0)
                if fill_ratio >= 0.3:
                    wall.status = "consumed"
                else:
                    wall.status = "pulled"
                wall.spoof_score = spoof_score(
                    lifetime_ms=wall.persistence_ms,
                    fill_ratio=fill_ratio,
                    vanished_at_touch=True,
                    config=self.config,
                )
                self._last_quantity.pop(key, None)

            # Keep memory bounded: retain recent inactive walls for the feed.
            if len(self._walls) > 300:
                inactive = sorted(
                    (w for w in self._walls.values() if not w.is_active),
                    key=lambda w: w.last_seen,
                )
                for wall in inactive[: len(self._walls) - 300]:
                    self._walls.pop((wall.side, wall.price), None)

            active = [w for w in self._walls.values() if w.is_active]
            active.sort(key=lambda w: w.notional, reverse=True)
            return active[:20]

    def record_trade(self, price: float, quantity: float, aggressive_side: str) -> None:
        """Attribute executed volume to a nearby wall.

        A bid wall is filled by aggressive selling at or below its price; an ask
        wall by aggressive buying at or above it. Matching is exact on price to
        avoid inventing attribution.
        """

        side = "ask" if aggressive_side == "buy" else "bid"
        with self._lock:
            wall = self._walls.get((side, price))
            if wall is not None:
                wall.filled_quantity += quantity

    def active_walls(self) -> list[WallObservation]:
        with self._lock:
            return sorted(
                (w for w in self._walls.values() if w.is_active),
                key=lambda w: w.notional,
                reverse=True,
            )[:20]

    def all_walls(self) -> list[WallObservation]:
        with self._lock:
            return sorted(self._walls.values(), key=lambda w: w.last_seen, reverse=True)[:100]

    def reset(self) -> None:
        with self._lock:
            self._walls.clear()
            self._last_quantity.clear()


def cluster_walls(
    levels: Sequence[tuple[float, float]],
    *,
    tolerance_pct: float = 0.0015,
) -> list[tuple[float, float]]:
    """Aggregate adjacent levels into clusters (price, notional).

    Useful for showing that size is stacked over a band rather than sitting on a
    single tick. The threshold for calling the cluster a wall remains the same as
    per-level detection.
    """

    if not levels:
        return []
    ordered = sorted(levels, key=lambda item: item[0])
    clusters: list[tuple[float, float]] = []
    current_price, current_notional = ordered[0][0], ordered[0][0] * ordered[0][1]
    for price, quantity in ordered[1:]:
        tolerance = max(current_price * tolerance_pct, 1e-12)
        if price - current_price <= tolerance:
            current_notional += price * quantity
        else:
            clusters.append((current_price, current_notional))
            current_price, current_notional = price, price * quantity
    clusters.append((current_price, current_notional))
    return clusters
