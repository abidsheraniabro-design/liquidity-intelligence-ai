"""Thread-safe local order book with snapshot/diff synchronisation.

Exchange protocols differ in field names but share the same invariant: a diff may
only be applied if it is contiguous with the last known update. Any gap raises
``SequenceGapError`` so the caller can resync instead of silently corrupting the
book.
"""

from __future__ import annotations

import threading
from typing import Iterable, Sequence

from ..core.errors import SequenceGapError
from ..core.utils import now_ms


class OrderBook:
    """Level-2 book for one exchange/symbol pair."""

    def __init__(
        self,
        exchange: str,
        symbol: str,
        *,
        depth_limit: int = 1000,
        stale_ms: int = 5_000,
    ) -> None:
        self.exchange = exchange.lower()
        self.symbol = symbol.upper()
        self.depth_limit = depth_limit
        self.stale_ms = stale_ms
        self._bids: dict[float, float] = {}
        self._asks: dict[float, float] = {}
        self._lock = threading.RLock()
        self.last_update_id: int | None = None
        self.last_seq: int | None = None
        self.last_event_time: int | None = None
        self.last_received_ms: int | None = None
        self.status = "empty"
        self.message = ""
        self.sequence_errors = 0
        self.updates_applied = 0

    # ------------------------------------------------------------------ #
    # Properties
    # ------------------------------------------------------------------ #
    @property
    def ready(self) -> bool:
        with self._lock:
            return bool(self._bids) and bool(self._asks)

    @property
    def best_bid(self) -> float | None:
        with self._lock:
            return max(self._bids) if self._bids else None

    @property
    def best_ask(self) -> float | None:
        with self._lock:
            return min(self._asks) if self._asks else None

    @property
    def mid(self) -> float | None:
        bid, ask = self.best_bid, self.best_ask
        if bid is None or ask is None:
            return None
        return (bid + ask) / 2.0

    @property
    def spread(self) -> float | None:
        bid, ask = self.best_bid, self.best_ask
        if bid is None or ask is None:
            return None
        return ask - bid

    def is_stale(self, *, now: int | None = None) -> bool:
        if self.last_received_ms is None:
            return True
        return (now or now_ms()) - self.last_received_ms > self.stale_ms

    # ------------------------------------------------------------------ #
    # Mutation
    # ------------------------------------------------------------------ #
    def apply_snapshot(
        self,
        bids: Iterable[tuple[float, float]],
        asks: Iterable[tuple[float, float]],
        *,
        last_update_id: int | None = None,
        seq: int | None = None,
        event_time: int | None = None,
    ) -> None:
        """Replace the book with an exchange snapshot."""

        bid_map = {float(p): float(q) for p, q in bids if float(q) > 0}
        ask_map = {float(p): float(q) for p, q in asks if float(q) > 0}
        with self._lock:
            self._bids = bid_map
            self._asks = ask_map
            self.last_update_id = last_update_id
            self.last_seq = seq
            self.last_event_time = event_time
            self.last_received_ms = now_ms()
            self.status = "live" if bid_map and ask_map else "syncing"
            self.message = ""

    def apply_diff(
        self,
        bids: Iterable[tuple[float, float]],
        asks: Iterable[tuple[float, float]],
        *,
        first_update_id: int | None = None,
        final_update_id: int | None = None,
        prev_seq: int | None = None,
        seq: int | None = None,
        event_time: int | None = None,
    ) -> int:
        """Apply an incremental update and return how many levels changed.

        Raises ``SequenceGapError`` when continuity cannot be proven.
        """

        with self._lock:
            if self.status != "live":
                raise SequenceGapError(
                    f"{self.exchange} {self.symbol}: diff received before a snapshot reset"
                )

            if final_update_id is not None:
                if self.last_update_id is not None:
                    if final_update_id <= self.last_update_id:
                        return 0  # already covered by the snapshot
                    if first_update_id is not None and first_update_id > self.last_update_id + 1:
                        self.sequence_errors += 1
                        self.status = "syncing"
                        self.message = (
                            f"update gap: expected first id <= {self.last_update_id + 1}, "
                            f"got {first_update_id}"
                        )
                        raise SequenceGapError(self.message)
                self.last_update_id = final_update_id

            if seq is not None:
                if prev_seq is not None and self.last_seq is not None and prev_seq != self.last_seq:
                    self.sequence_errors += 1
                    self.status = "syncing"
                    self.message = f"sequence gap: expected {self.last_seq}, got prevSeq {prev_seq}"
                    raise SequenceGapError(self.message)
                self.last_seq = seq

            changed = 0
            for side, levels in (("bid", bids), ("ask", asks)):
                target = self._bids if side == "bid" else self._asks
                for raw_price, raw_qty in levels:
                    price, quantity = float(raw_price), float(raw_qty)
                    if quantity <= 0:
                        if price in target:
                            del target[price]
                            changed += 1
                    else:
                        if target.get(price) != quantity:
                            changed += 1
                        target[price] = quantity

            self._trim()
            self.last_event_time = event_time or self.last_event_time
            self.last_received_ms = now_ms()
            self.updates_applied += 1
            return changed

    def _trim(self) -> None:
        if len(self._bids) > self.depth_limit:
            keep = sorted(self._bids, reverse=True)[: self.depth_limit]
            self._bids = {p: self._bids[p] for p in keep}
        if len(self._asks) > self.depth_limit:
            keep = sorted(self._asks)[: self.depth_limit]
            self._asks = {p: self._asks[p] for p in keep}

    # ------------------------------------------------------------------ #
    # Reads
    # ------------------------------------------------------------------ #
    def levels(self, count: int) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
        with self._lock:
            bids = sorted(self._bids.items(), key=lambda kv: kv[0], reverse=True)[:count]
            asks = sorted(self._asks.items(), key=lambda kv: kv[0])[:count]
            return bids, asks

    def mark_stale(self, message: str = "feed inactive") -> None:
        with self._lock:
            self.status = "stale" if self.ready else "unavailable"
            self.message = message

    def reset(self, reason: str = "resync requested") -> None:
        with self._lock:
            self._bids.clear()
            self._asks.clear()
            self.last_update_id = None
            self.last_seq = None
            self.status = "syncing"
            self.message = reason

    def to_dict(self, count: int = 50) -> dict:
        bids, asks = self.levels(count)
        mid = self.mid
        return {
            "exchange": self.exchange,
            "symbol": self.symbol,
            "status": self.status,
            "message": self.message,
            "best_bid": self.best_bid,
            "best_ask": self.best_ask,
            "mid": mid,
            "spread": self.spread,
            "last_update_id": self.last_update_id,
            "last_seq": self.last_seq,
            "last_event_time": self.last_event_time,
            "last_received_ms": self.last_received_ms,
            "stale": self.is_stale(),
            "bids": [{"price": p, "quantity": q} for p, q in bids],
            "asks": [{"price": p, "quantity": q} for p, q in asks],
        }
