"""Liquidity pools, sweep detection and premium/discount."""

from __future__ import annotations

from backend.core.types import Candle, PoolSide
from backend.indicators.core import atr
from backend.smc.liquidity_pools import (
    detect_liquidity_pools,
    detect_sweeps,
    nearest_pool,
    pools_between,
)
from backend.smc.market_structure import analyze_market_structure
from backend.smc.premium_discount import analyze_premium_discount
from conftest import make_candle, ohlc_candles, path_candles


def equal_highs_candles() -> list[Candle]:
    # Two swing highs at (almost) the same price, then a wick sweep that closes
    # back below them, followed by bearish follow-through.
    return ohlc_candles(
        [
            (100, 100.6, 99.4, 100),
            (100, 105.0, 99.8, 104.8),
            (104.8, 110.2, 104.5, 109.9),  # first swing high
            (109.9, 109.8, 104.5, 105.2),
            (105.2, 109.9, 104.8, 109.5),
            (109.5, 110.3, 105.0, 109.8),  # second, near-equal swing high
            (109.8, 110.0, 104.5, 105.0),
            (105.0, 110.1, 104.8, 109.9),
            (109.9, 112.6, 109.4, 109.6),  # sweep: wick above, close below
            (109.6, 109.9, 105.5, 106.0),
            (106.0, 106.8, 103.2, 103.8),  # follow-through below the sweep low
        ]
    )


def test_equal_highs_are_clustered_as_buy_side_liquidity():
    candles = equal_highs_candles()
    pools = detect_liquidity_pools(candles, atr=1.5)
    buy_side = [p for p in pools if p.side == PoolSide.BUY_SIDE]
    assert buy_side, "expected buy-side pools"
    assert any(p.kind.value == "equal_highs" for p in buy_side), [
        p.kind.value for p in buy_side
    ]
    for pool in pools:
        assert pool.low <= pool.high
        assert pool.price > 0
        assert pool.timeframe == "4h"


def test_sweep_is_marked_and_reversal_flagged():
    candles = equal_highs_candles()
    atr_series = atr(candles, period=5)
    pools = detect_liquidity_pools(candles, atr=1.5)
    sweeps = detect_sweeps(candles, pools, atr_series=atr_series, recent_bars=10)
    assert sweeps, "the spike above equal highs should be a sweep"
    for sweep in sweeps:
        assert sweep.pool.side == PoolSide.BUY_SIDE
        assert sweep.extreme >= sweep.pool.high
        assert sweep.index < len(candles)
        assert isinstance(sweep.reversed, bool)


def test_nearest_pool_and_pools_between():
    candles = equal_highs_candles()
    pools = detect_liquidity_pools(candles, atr=1.5)
    price = candles[-1].close
    pool = nearest_pool(pools, price, PoolSide.BUY_SIDE, include_swept=True)
    assert pool is not None
    assert pool.side == PoolSide.BUY_SIDE
    assert pool.price >= price
    between = pools_between(pools, price, price * 1.5, PoolSide.BUY_SIDE)
    assert all(price <= p.price <= price * 1.5 for p in between)


def test_dealing_range_premium_discount():
    # A staircase with confirmed swings; the last close sits near the top.
    candles = path_candles([100, 130, 105, 140, 110, 150, 120, 160], bars_per_leg=5)
    structure = analyze_market_structure(candles)
    state = analyze_premium_discount(candles, structure)
    assert state.high is not None and state.low is not None
    assert state.high >= state.low
    assert state.equilibrium == (state.high + state.low) / 2
    assert state.position in {"premium", "discount", "equilibrium", "unknown"}
    assert 0.0 <= state.position_pct <= 1.0
