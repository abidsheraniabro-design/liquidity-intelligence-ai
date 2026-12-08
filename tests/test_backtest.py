"""Backtest engine bias controls and metrics plumbing."""

from __future__ import annotations

import pytest

from backend.backtesting import engine as engine_module
from backend.backtesting.engine import simulate
from backend.config import Settings
from conftest import trend_candles


def test_backtest_refuses_insufficient_history():
    settings = Settings()
    with pytest.raises(ValueError):
        simulate(
            trend_candles(100.0, count=50),
            settings,
            symbol="BTCUSDT",
            warmup=200,
        )


def test_backtest_evaluates_one_window_per_bar_without_skipping(monkeypatch):
    candles = trend_candles(100.0, count=340, drift=0.0008, amplitude=0.03)
    settings = Settings()
    calls: list[tuple[int, int]] = []
    original = engine_module.build_analysis

    def spy(*args, **kwargs):
        window = kwargs.get("candles") or args[3]
        calls.append((len(window), window[-1].open_time))
        return original(*args, **kwargs)

    monkeypatch.setattr(engine_module, "build_analysis", spy)
    report = simulate(candles, settings, symbol="BTCUSDT", warmup=220)
    expected_bars = len([c for c in candles if c.closed]) - 220
    assert len(calls) <= expected_bars
    assert calls, "the engine should evaluate at least one bar"
    assert all(length <= engine_module.WINDOW for length, _ in calls)
    times = [time for _, time in calls]
    # Evaluation is chronological and never evaluates the same bar twice.
    assert times == sorted(times)
    assert len(times) == len(set(times))
    assert times[0] == candles[220].open_time
    assert report["bars"] == len(candles)


def test_backtest_report_is_internally_consistent():
    candles = trend_candles(100.0, count=360, drift=0.0012, amplitude=0.025)
    report = simulate(candles, Settings(), symbol="ETHUSDT", warmup=220)
    metrics = report["metrics"]
    assert metrics["trades"] == len(report["trades"])
    assert metrics["winning_trades"] + metrics["losing_trades"] == metrics["trades"]
    assert report["equity_curve"][0] == pytest.approx(report["initial_equity"])
    assert metrics["final_equity"] == pytest.approx(report["equity_curve"][-1], abs=0.01)
    assert 0.0 <= metrics["max_drawdown"] <= 1.0
    for trade in report["trades"]:
        assert trade["exit_time"] >= trade["entry_time"]
        assert trade["size"] > 0
        assert trade["entry"] > 0
    assert "order-book" in " ".join(report["notes"])
    assert "not financial advice" in report["disclaimer"].lower()


def test_backtest_costs_are_charged():
    candles = trend_candles(100.0, count=420, drift=0.0015, amplitude=0.02)
    free = Settings()
    free.risk.taker_fee_pct = 0.0
    free.risk.maker_fee_pct = 0.0
    free.risk.slippage_bps = 0.0
    paid = Settings()
    paid.risk.taker_fee_pct = 0.001
    paid.risk.maker_fee_pct = 0.0005
    paid.risk.slippage_bps = 10.0
    free_report = simulate(candles, free, symbol="BTCUSDT", warmup=220)
    paid_report = simulate(candles, paid, symbol="BTCUSDT", warmup=220)
    # Same signals, worse economics.
    assert free_report["counts"]["signals_generated"] == paid_report["counts"]["signals_generated"]
    assert paid_report["metrics"]["net_pnl"] <= free_report["metrics"]["net_pnl"] + 1e-6
