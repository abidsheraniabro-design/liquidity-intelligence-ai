"""End-to-end decision pipeline on synthetic data (no network)."""

from __future__ import annotations

from backend.config import Settings
from backend.core.types import SignalDirection, Trend
from backend.strategy.decision_engine import decide
from backend.strategy.pipeline import build_analysis
from conftest import trend_candles


def analyse(candles):
    settings = Settings()
    settings.risk.account_equity = 10_000.0
    ctx = build_analysis(
        symbol="BTCUSDT",
        exchange="binance",
        timeframe="4h",
        candles=candles,
        settings=settings,
    )
    return ctx, decide(ctx, settings)


def test_pipeline_builds_context_without_lookahead_crashes():
    candles = trend_candles(100.0, count=320, drift=0.0006, amplitude=0.03)
    ctx, signal = analyse(candles)
    assert len(ctx.candles) == 320
    assert ctx.price > 0
    assert ctx.atr > 0
    assert ctx.structure.trend in (Trend.BULLISH, Trend.BEARISH, Trend.RANGE)
    assert ctx.data_quality.closed_count == 320
    assert 0.0 <= signal.score <= 100.0
    assert signal.direction in (
        SignalDirection.LONG,
        SignalDirection.SHORT,
        SignalDirection.WAIT,
    )


def test_wait_never_carries_a_trade_plan():
    candles = trend_candles(100.0, count=260, drift=0.0, amplitude=0.05)
    _, signal = analyse(candles)
    if signal.direction == SignalDirection.WAIT:
        assert signal.plan is None
        assert signal.explanation


def test_trade_plan_invariants_when_actionable():
    # A sustained trend gives the structure engine something to work with.
    candles = trend_candles(100.0, count=420, drift=0.0015, amplitude=0.02)
    ctx, signal = analyse(candles)
    if signal.direction in (SignalDirection.LONG, SignalDirection.SHORT):
        plan = signal.plan
        assert plan is not None
        long = signal.direction == SignalDirection.LONG
        if long:
            assert plan.stop_loss < plan.entry_reference < plan.take_profits[0].price
        else:
            assert plan.take_profits[0].price < plan.entry_reference < plan.stop_loss
        assert plan.entry_low <= plan.entry_high
        assert plan.risk_reward >= 2.0
        assert plan.position_size >= 0
        assert plan.risk_amount <= 10_000.0 * 0.01 + 1e-6
        assert plan.invalidation and plan.management


def test_insufficient_data_yields_wait_with_reason():
    candles = trend_candles(100.0, count=30)
    ctx, signal = analyse(candles)
    assert signal.direction == SignalDirection.WAIT
    assert "50" in signal.explanation or "closed 4H candles" in signal.explanation
    assert signal.plan is None


def test_decision_is_deterministic_for_the_same_input():
    candles = trend_candles(100.0, count=300, drift=0.0008, amplitude=0.02)
    _, first = analyse(candles)
    _, second = analyse(candles)
    assert first.direction == second.direction
    assert first.score == second.score
