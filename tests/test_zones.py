"""Order-block and fair-value-gap detection invariants."""

from __future__ import annotations

from backend.core.types import Trend, ZoneKind
from backend.indicators.core import atr
from backend.smc.fair_value_gaps import active_fvgs, detect_fair_value_gaps, derive_ifvgs
from backend.smc.market_structure import analyze_market_structure
from backend.smc.order_blocks import (
    derive_breaker_blocks,
    derive_mitigation_blocks,
    detect_order_blocks,
    zone_reaction,
)
from conftest import ohlc_candles, path_candles


def displacement_series():
    """A rally with an explicit imbalance inside the impulse."""

    rows = [
        (100, 101, 99, 100),      # 0
        (100, 101, 99, 99.5),     # 1 down candle -> OB candidate
        (99.5, 104, 99.4, 103.8),  # 2 impulse up
        (103.8, 107, 103.7, 106.8),  # 3 leaves a gap above 101
        (106.8, 108, 105.5, 107.5),  # 4
        (107.5, 109, 106.5, 108.2),  # 5
        (108.2, 109.5, 107.0, 107.8),  # 6
        (107.8, 108.5, 106.0, 106.4),  # 7 retrace into the gap
        (106.4, 107.0, 105.2, 105.8),  # 8
        (105.8, 107.5, 105.5, 107.2),  # 9
    ]
    return ohlc_candles(rows)


def test_fair_value_gap_is_a_valid_zone():
    candles = displacement_series()
    atr_series = atr(candles, period=3)
    gaps = detect_fair_value_gaps(candles, atr_series, min_gap_atr=0.05)
    assert gaps, "expected the 3-candle imbalance to be detected"
    for gap in gaps:
        assert gap.kind == ZoneKind.FVG
        assert gap.top > gap.bottom
        assert gap.confirmed
        assert gap.direction in (Trend.BULLISH, Trend.BEARISH)
        assert gap.index >= 2
        ifvs = derive_ifvgs([gap])
        for derived in ifvs:
            assert derived.kind == ZoneKind.IFVG
            assert derived.bottom <= derived.top


def test_order_block_requires_displacement_and_is_bounded():
    candles = path_candles([100, 99, 106, 105, 112, 111, 118], bars_per_leg=4)
    atr_series = atr(candles, period=5)
    structure = analyze_market_structure(candles)
    zones = detect_order_blocks(candles, atr_series, structure, displacement_factor=0.8)
    for zone in zones:
        assert zone.kind == ZoneKind.ORDER_BLOCK
        assert zone.top > zone.bottom
        assert zone.direction in (Trend.BULLISH, Trend.BEARISH)
        assert zone.confirmed
        # Confirmation cannot precede the candle that created the block.
        assert zone.confirmed_index >= zone.index
        assert zone.strength >= 0
        reaction, _ = zone_reaction(zone, candles)
        assert isinstance(reaction, bool)


def test_derived_breaker_and_mitigation_blocks_keep_prices_sane():
    candles = path_candles([120, 112, 118, 108, 116, 104, 114], bars_per_leg=4)
    atr_series = atr(candles, period=5)
    zones = detect_order_blocks(candles, atr_series, displacement_factor=0.6)
    for derived in derive_breaker_blocks(zones) + derive_mitigation_blocks(zones):
        assert derived.bottom <= derived.top
        assert derived.kind in (ZoneKind.BREAKER, ZoneKind.MITIGATION_BLOCK)


def test_active_fvgs_filters_direction():
    candles = displacement_series()
    gaps = detect_fair_value_gaps(candles, atr(candles, period=3), min_gap_atr=0.05)
    bullish = active_fvgs(gaps, direction=Trend.BULLISH)
    assert all(g.direction == Trend.BULLISH and not g.invalidated for g in bullish)
