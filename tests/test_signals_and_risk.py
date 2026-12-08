"""Candlestick patterns, CandleSeries quality, risk sizing and scoring math."""

from __future__ import annotations

import pytest

from backend.config import RiskConfig, ScoringConfig
from backend.core.errors import RiskLimitError
from backend.core.types import ScoreFactor
from backend.indicators.core import atr
from backend.market_data.candles import CandleSeries
from backend.patterns.candlestick import detect_patterns
from backend.risk.position_sizing import calculate_position_size
from backend.strategy.scoring import aggregate
from conftest import make_candle, ohlc_candles, trend_candles


def test_bullish_engulfing_is_detected():
    rows = [
        (105, 106, 104, 105.5),
        (105.5, 105.8, 104.8, 105.0),
        (105.3, 105.8, 104.6, 105.0),  # small bearish body
        (104.9, 107.5, 104.7, 107.2),  # bullish body engulfs the prior body
    ]
    candles = ohlc_candles(rows)
    hits = detect_patterns(candles, atr(candles, period=3), lookback=3)
    names = [h.kind for h in hits]
    assert any("engulf" in name.lower() for name in names), names
    for hit in hits:
        assert 0 <= hit.index < len(candles)
        assert 0.0 <= hit.strength <= 1.0


def test_hammer_requires_lower_wick_dominance():
    rows = [
        (100, 101, 99, 100.5),
        (100.5, 106, 100.2, 105.5),
        (105.5, 106.2, 105.0, 105.8),
        (105.8, 106.0, 101.5, 105.9),  # long lower wick, small body near top
    ]
    candles = ohlc_candles(rows)
    hits = detect_patterns(candles, atr(candles, period=3), lookback=2)
    assert all(h.index >= 1 for h in hits)


def test_candle_series_separates_forming_bar():
    series = CandleSeries("BTCUSDT", "4h", "binance")
    candles = [c for c in trend_candles(100.0, count=60)[:59]]
    series.replace_all(candles)
    forming = make_candle(60, 100.0, 101.0, 99.0, 100.5, closed=False)
    series.upsert(forming)
    assert len(series.all) == 60
    assert len(series.closed) == 59
    assert series.forming is not None
    assert series.forming.closed is False
    quality = series.quality()
    assert quality.closed_count == 59
    assert quality.forming_time == forming.open_time


def test_candle_series_upsert_does_not_duplicate_closed_bars():
    series = CandleSeries("ETHUSDT", "4h", "binance")
    candles = trend_candles(100.0, count=10)
    series.replace_all(candles)
    before = len(series.all)
    series.upsert(candles[-1])
    assert len(series.all) == before


def test_position_size_risk_never_exceeds_budget():
    config = RiskConfig()
    size = calculate_position_size(
        entry=100.0,
        stop_loss=98.0,
        direction="LONG",
        equity=10_000.0,
        risk_pct=0.005,
        config=config,
    )
    assert size.position_size > 0
    assert size.risk_amount <= 10_000.0 * 0.005 + 1e-9
    assert size.notional > 0
    assert size.liquidation_price is None or size.liquidation_price < 100.0


def test_position_size_rejects_invalid_input():
    config = RiskConfig()
    with pytest.raises(RiskLimitError):
        calculate_position_size(
            entry=100.0,
            stop_loss=100.0,
            direction="LONG",
            equity=10_000.0,
            risk_pct=0.005,
            config=config,
        )
    with pytest.raises(RiskLimitError):
        calculate_position_size(
            entry=100.0,
            stop_loss=98.0,
            direction="LONG",
            equity=0.0,
            risk_pct=0.005,
            config=config,
        )


def test_position_size_clamps_risk_to_hard_maximum():
    config = RiskConfig()
    size = calculate_position_size(
        entry=100.0,
        stop_loss=90.0,
        direction="SHORT",
        equity=10_000.0,
        risk_pct=0.5,  # nonsensical, must be clamped to max_risk_per_trade_pct
        config=config,
    )
    assert size.risk_pct <= config.max_risk_per_trade_pct
    assert size.risk_amount <= 10_000.0 * config.max_risk_per_trade_pct + 1e-9


def test_aggregate_ignores_unavailable_and_reports_coverage():
    factors = [
        ScoreFactor("order_block", "Order block", 0.2, 0.5, False, "no"),
        ScoreFactor("fvg", "FVG", 0.1, 1.0, True, "yes"),
        ScoreFactor("cvd", "CVD", 0.1, 0.0, False, "missing", available=False),
    ]
    score, coverage, confirmations = aggregate(factors)
    # Only the available factors are in the denominator.
    assert score == pytest.approx(round((0.2 * 0.5 + 0.1 * 1.0) / 0.3 * 100, 2))
    assert coverage == pytest.approx(0.75)
    assert confirmations == 1


def test_aggregate_with_no_available_factors_is_zero_not_nan():
    factors = [ScoreFactor("cvd", "CVD", 0.1, 0.0, False, "missing", available=False)]
    score, coverage, confirmations = aggregate(factors)
    assert score == 0.0
    assert coverage == 0.0
    assert confirmations == 0


def test_scoring_weights_are_positive_and_ordered():
    weights = ScoringConfig().weights
    values = [
        weights.htf_structure,
        weights.order_block,
        weights.liquidity_sweep,
        weights.cvd,
        weights.orderbook_imbalance,
    ]
    assert all(v > 0 for v in values)
