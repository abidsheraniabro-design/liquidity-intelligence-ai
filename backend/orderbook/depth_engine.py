"""Depth aggregation: turns a raw book into explainable metrics and a payload."""

from __future__ import annotations

from typing import Sequence

from ..config import OrderBookConfig
from ..core.types import OrderBookMetrics
from ..core.utils import now_ms, safe_div
from .book import OrderBook
from .imbalance import compute_imbalance
from .liquidity_walls import LiquidityWallDetector


class DepthEngine:
    """Stateless metrics + stateful wall tracking around an :class:`OrderBook`."""

    def __init__(
        self,
        config: OrderBookConfig | None = None,
        wall_detector: LiquidityWallDetector | None = None,
    ) -> None:
        self.config = config or OrderBookConfig()
        self.walls = wall_detector or LiquidityWallDetector(self.config)

    def metrics(self, book: OrderBook) -> OrderBookMetrics:
        timestamp = now_ms()
        if not book.ready:
            return OrderBookMetrics(
                exchange=book.exchange,
                symbol=book.symbol,
                timestamp=timestamp,
                status="unavailable" if book.status != "syncing" else "syncing",
                message=book.message or "order book not synchronised",
                last_update_id=book.last_update_id,
                sequence_ok=book.sequence_errors == 0,
            )

        bids, asks = book.levels(self.config.window_levels)
        result = compute_imbalance(bids, asks)
        best_bid, best_ask = book.best_bid, book.best_ask
        mid = book.mid
        spread = book.spread
        spread_bps = safe_div(spread, mid, 0.0) * 10_000 if spread is not None and mid else None

        stale = book.is_stale()
        status = "stale" if stale else "live"
        message = "feed is stale" if stale else ""

        active_walls = self.walls.active_walls()
        # Refresh wall state even on a stale snapshot would be misleading, so
        # only advance the detector while the book is live.
        if not stale:
            bid_levels, ask_levels = book.levels(self.config.levels)
            self.walls.update("bid", bid_levels, timestamp=timestamp)
            self.walls.update("ask", ask_levels, timestamp=timestamp)
            active_walls = self.walls.active_walls()

        return OrderBookMetrics(
            exchange=book.exchange,
            symbol=book.symbol,
            timestamp=timestamp,
            status=status,
            best_bid=best_bid,
            best_ask=best_ask,
            mid=mid,
            spread=spread,
            spread_bps=round(spread_bps, 2) if spread_bps is not None else None,
            bid_volume=result.bid_volume,
            ask_volume=result.ask_volume,
            bid_notional=result.bid_notional,
            ask_notional=result.ask_notional,
            imbalance=result.imbalance,
            depth_imbalance_pct=result.bid_share_pct,
            pressure=result.pressure,
            concentration=result.concentration,
            depth_window=float(self.config.window_levels),
            levels=result.depth_levels,
            walls=active_walls,
            last_update_id=book.last_update_id,
            sequence_ok=book.sequence_errors == 0,
            message=message,
        )

    def payload(self, book: OrderBook, *, depth: int = 50) -> dict:
        """Depth-curve payload for the dashboard (levels + cumulative size)."""

        bids, asks = book.levels(depth)
        bid_series = []
        cumulative = 0.0
        for price, quantity in bids:
            cumulative += quantity
            bid_series.append({"price": price, "quantity": quantity, "cumulative": round(cumulative, 8)})
        ask_series = []
        cumulative = 0.0
        for price, quantity in asks:
            cumulative += quantity
            ask_series.append({"price": price, "quantity": quantity, "cumulative": round(cumulative, 8)})

        metrics = self.metrics(book)
        return {
            "book": book.to_dict(depth),
            "metrics": metrics.to_dict(),
            "bids": bid_series,
            "asks": ask_series,
            "walls": [wall.to_dict() for wall in metrics.walls],
        }

    def feed_trade(self, price: float, quantity: float, aggressive_side: str) -> None:
        self.walls.record_trade(price, quantity, aggressive_side)


def summarise_walls(walls: Sequence) -> dict:
    """Aggregate active walls for the structure panel."""

    bid_walls = [w for w in walls if w.side == "bid"]
    ask_walls = [w for w in walls if w.side == "ask"]
    largest_bid = max(bid_walls, key=lambda w: w.notional, default=None)
    largest_ask = max(ask_walls, key=lambda w: w.notional, default=None)
    return {
        "bid_walls": len(bid_walls),
        "ask_walls": len(ask_walls),
        "largest_bid": largest_bid.to_dict() if largest_bid else None,
        "largest_ask": largest_ask.to_dict() if largest_ask else None,
        "possible_spoof_patterns": sum(1 for w in walls if w.spoof_score >= 0.6),
    }
