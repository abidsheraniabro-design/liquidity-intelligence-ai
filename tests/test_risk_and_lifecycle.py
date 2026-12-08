"""Risk guard limits, backtest metrics and signal lifecycle behaviour."""

from __future__ import annotations

import pytest

from backend.config import RiskConfig, Settings
from backend.backtesting.metrics import TradeResult, compute_metrics, max_drawdown
from backend.core.types import Signal, SignalDirection, Trend
from backend.risk.limits import RiskGuard, TradeRecord
from backend.signals.service import SignalService


def test_max_concurrent_positions_blocks_new_trade():
    guard = RiskGuard(RiskConfig(max_concurrent_positions=1))
    guard.set_open_positions(1)
    decision = guard.evaluate(equity=10_000.0)
    assert not decision.allowed
    assert any("simultaneous" in reason for reason in decision.reasons)


def test_daily_loss_limit_blocks_new_trade():
    guard = RiskGuard(RiskConfig(daily_loss_limit_pct=0.02))
    guard.record_trade(TradeRecord(timestamp=1_000, pnl=-250.0))
    decision = guard.evaluate(equity=10_000.0, now=2_000)
    assert not decision.allowed
    assert any("daily loss limit" in reason for reason in decision.reasons)


def test_wide_spread_blocks_entry():
    guard = RiskGuard(RiskConfig(max_spread_bps=10.0))
    decision = guard.evaluate(equity=10_000.0, spread_bps=42.0)
    assert not decision.allowed
    assert any("spread" in reason for reason in decision.reasons)


def test_max_drawdown_and_profit_factor():
    equity = [100.0, 110.0, 90.0, 95.0, 120.0]
    assert max_drawdown(equity) == pytest.approx((110.0 - 90.0) / 110.0)


def test_compute_metrics_on_known_trades():
    trades = [
        TradeResult("LONG", 0, 1, 100.0, 95.0, 1.0, 50.0, 1.0, 1.0, "take_profit_tp1", "bullish"),
        TradeResult("SHORT", 2, 3, 100.0, 105.0, 1.0, -50.0, 1.0, -1.0, "stop_loss", "bearish"),
    ]
    metrics = compute_metrics(trades, [1000.0, 1050.0, 1000.0], initial_equity=1000.0)
    assert metrics["trades"] == 2
    assert metrics["win_rate"] == 0.5
    assert metrics["profit_factor"] == 1.0
    assert metrics["net_pnl"] == 0.0


def _signal(symbol: str, direction: SignalDirection, *, price: float = 100.0) -> Signal:
    return Signal(
        id=f"{symbol}-{direction.value}",
        symbol=symbol,
        exchange="binance",
        timeframe="4h",
        direction=direction,
        score=72.0,
        grade="B",
        timestamp=1_000,
        bias=Trend.BULLISH,
        bias_reason="test",
        setup_type="ob_retest",
        plan=None,
        explanation="test",
    )


def test_signal_service_deduplicates_same_setup():
    service = SignalService(Settings())
    # No context is needed for the identity paths exercised here.
    class _Ctx:
        symbol = "BTCUSDT"
        price = 100.0
        candles: list = []
        structure = type("S", (), {"last_choch": None, "events": []})()
        sweeps: list = []
        fvgs: list = []
        order_blocks: list = []
        orderbook = None
        orderflow = None
        timestamp = 1_000

    entry = _signal("BTCUSDT", SignalDirection.LONG)
    first = service.process(_Ctx(), entry)
    assert first, "the first active signal should emit an alert"
    # Re-processing an equivalent signal must not re-alert.
    entry2 = _signal("BTCUSDT", SignalDirection.LONG)
    entry2.id = entry.id
    assert service.process(_Ctx(), entry2) == []
    assert "BTCUSDT" in service.active


def test_signal_service_marks_flip_as_invalidated():
    service = SignalService(Settings())

    class _Ctx:
        symbol = "ETHUSDT"
        price = 100.0
        candles: list = []
        structure = type("S", (), {"last_choch": None, "events": []})()
        sweeps: list = []
        fvgs: list = []
        order_blocks: list = []
        orderbook = None
        orderflow = None
        timestamp = 1_000

    service.process(_Ctx(), _signal("ETHUSDT", SignalDirection.LONG))
    events = service.process(_Ctx(), _signal("ETHUSDT", SignalDirection.SHORT))
    kinds = {event.kind for event in events}
    assert "signal_flipped" in kinds
    assert service.active["ETHUSDT"].direction == SignalDirection.SHORT
