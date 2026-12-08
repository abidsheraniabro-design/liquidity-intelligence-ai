"""Order-book synchronisation, imbalance, walls and order flow."""

from __future__ import annotations

import pytest

from backend.config import OrderBookConfig
from backend.core.errors import SequenceGapError
from backend.core.utils import now_ms
from backend.orderbook.book import OrderBook
from backend.orderbook.depth_engine import DepthEngine
from backend.orderbook.imbalance import compute_imbalance
from backend.orderbook.liquidity_walls import LiquidityWallDetector
from backend.orderbook.orderflow import OrderFlowTracker, Trade


def fresh_book() -> OrderBook:
    book = OrderBook("binance", "BTCUSDT", stale_ms=5_000)
    book.apply_snapshot(
        bids=[(100.0, 2.0), (99.5, 3.0), (99.0, 4.0)],
        asks=[(100.5, 2.5), (101.0, 3.5), (101.5, 5.0)],
        last_update_id=100,
        event_time=now_ms(),
    )
    return book


def test_snapshot_sets_best_prices_and_spread():
    book = fresh_book()
    assert book.ready
    assert book.best_bid == 100.0
    assert book.best_ask == 100.5
    assert book.mid == pytest.approx(100.25)
    assert book.spread == pytest.approx(0.5)
    assert book.status == "live"


def test_diff_only_applies_contiguous_update_ids():
    book = fresh_book()
    changed = book.apply_diff(
        bids=[(99.5, 0.0), (100.2, 1.0)],
        asks=[],
        first_update_id=101,
        final_update_id=102,
    )
    assert changed == 2
    assert book.last_update_id == 102
    assert 99.5 not in dict(book.levels(10)[0])
    assert dict(book.levels(10)[0])[100.2] == 1.0


def test_sequence_gap_raises_and_marks_syncing():
    book = fresh_book()
    with pytest.raises(SequenceGapError):
        book.apply_diff(
            bids=[(100.1, 1.0)],
            asks=[],
            first_update_id=105,
            final_update_id=106,
        )
    assert book.status == "syncing"


def test_diff_before_snapshot_is_rejected():
    book = OrderBook("bybit", "ETHUSDT")
    with pytest.raises(SequenceGapError):
        book.apply_diff(bids=[], asks=[], final_update_id=1, seq=1)
    assert not book.ready


def test_prev_seq_continuity_for_okx_style_feeds():
    book = OrderBook("okx", "BTC-USDT")
    book.apply_snapshot([(100.0, 1.0)], [(101.0, 1.0)], seq=10, event_time=now_ms())
    book.apply_diff([(100.0, 1.5)], [], prev_seq=10, seq=11)
    assert book.last_seq == 11
    with pytest.raises(SequenceGapError):
        book.apply_diff([], [], prev_seq=99, seq=100)
    assert book.sequence_errors == 1


def test_staleness_is_detected():
    book = fresh_book()
    assert not book.is_stale()
    assert book.is_stale(now=book.last_received_ms + 60_000)
    book.mark_stale("feed inactive")
    assert book.status == "stale"


def test_imbalance_is_signed_and_bounded():
    book = fresh_book()
    bids, asks = book.levels(10)
    result = compute_imbalance(bids, asks)
    assert -1.0 <= result.imbalance <= 1.0
    assert result.pressure in {"buyers", "sellers", "balanced"}
    assert result.bid_notional > 0 and result.ask_notional > 0
    assert 0.0 <= result.concentration <= 1.0


def test_depth_engine_marks_stale_and_produces_payload():
    book = fresh_book()
    engine = DepthEngine(OrderBookConfig(stale_ms=0))
    metrics = engine.metrics(book)
    assert metrics.status in {"live", "stale"}
    payload = engine.payload(book, depth=3)
    assert len(payload["bids"]) <= 3
    assert payload["book"]["best_bid"] == 100.0
    assert "metrics" in payload


def test_wall_detection_finds_large_level():
    book = OrderBook("binance", "BTCUSDT")
    book.apply_snapshot(
        bids=[(100.0 - i * 0.1, 1.0) for i in range(20)] + [(98.0, 400.0)],
        asks=[(101.0 + i * 0.1, 1.0) for i in range(20)],
    )
    detector = LiquidityWallDetector(
        OrderBookConfig(wall_multiplier=4.0, wall_min_notional=100.0, persistence_snapshots=1)
    )
    bids, asks = book.levels(50)
    timestamp = now_ms()
    walls = detector.update("bid", bids, timestamp=timestamp) + detector.update(
        "ask", asks, timestamp=timestamp
    )
    prices = [w.price for w in walls]
    assert any(abs(p - 98.0) < 1e-9 for p in prices)
    assert detector.active_walls()


def test_orderflow_cvd_tracks_aggressive_side():
    tracker = OrderFlowTracker(window_ms=60_000)
    start = now_ms()
    for index, (qty, side) in enumerate(
        [(1.0, "buy"), (2.0, "buy"), (0.5, "sell"), (1.5, "sell")]
    ):
        tracker.add_trade(Trade(start + index * 1_000, 100.0 + index, qty, side))
    snapshot = tracker.snapshot()
    assert snapshot.available
    assert snapshot.trades == 4
    assert snapshot.buy_volume == pytest.approx(3.0)
    assert snapshot.sell_volume == pytest.approx(2.0)
    assert snapshot.delta == pytest.approx(1.0)
    assert snapshot.cvd == pytest.approx(1.0)
    assert 0.0 <= snapshot.buy_ratio <= 1.0


def test_orderflow_rejects_invalid_trades_and_reports_unavailable():
    tracker = OrderFlowTracker()
    tracker.add_trade(Trade(1, 0.0, 1.0, "buy"))
    tracker.add_trade(Trade(2, 100.0, 0.0, "buy"))
    assert tracker.snapshot().trades == 0
    assert not tracker.snapshot().available
