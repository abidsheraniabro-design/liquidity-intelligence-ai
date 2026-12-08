"""Analysis pipeline: closed candles in, complete explainable context out.

No network access happens here. The same function is used by live analysis, the
API and the backtester, which is what keeps live and historical results aligned.
"""

from __future__ import annotations

from typing import Sequence

from ..config import Settings
from ..core.types import Candle, OrderBookMetrics, Trend
from ..core.utils import now_ms
from ..indicators import atr as atr_series_fn
from ..indicators import relative_volume, volatility_percentile
from ..market_data.candles import CandleSeries, DataQuality
from ..orderbook.orderflow import OrderFlowSnapshot
from ..patterns.candlestick import detect_patterns
from ..smc.displacement import detect_displacement
from ..smc.fair_value_gaps import derive_ifvgs, detect_fair_value_gaps
from ..smc.liquidity_pools import detect_failed_breakouts, detect_liquidity_pools, detect_sweeps
from ..smc.market_structure import analyze_market_structure
from ..smc.order_blocks import (
    derive_breaker_blocks,
    derive_mitigation_blocks,
    detect_order_blocks,
)
from ..smc.premium_discount import analyze_premium_discount
from .context import AnalysisContext, MultiTimeframeView


def build_analysis(
    *,
    symbol: str,
    exchange: str,
    timeframe: str,
    candles: Sequence[Candle] | CandleSeries,
    settings: Settings,
    orderbook: OrderBookMetrics | None = None,
    orderflow: OrderFlowSnapshot | None = None,
    multi_timeframe: Sequence[MultiTimeframeView] = (),
    data_quality: DataQuality | None = None,
) -> AnalysisContext:
    """Run every confluence engine on the closed candle series."""

    if isinstance(candles, CandleSeries):
        series = candles
        closed = series.closed
        forming = series.forming
        quality = data_quality or series.quality()
    else:
        all_candles = list(candles)
        closed = [c for c in all_candles if c.closed]
        forming = next((c for c in reversed(all_candles) if not c.closed), None)
        series = CandleSeries(symbol, timeframe, exchange)
        series.replace_all(list(closed) + ([forming] if forming else []))
        quality = data_quality or series.quality()

    closed = closed[-settings.max_candles :]
    atr_series = atr_series_fn(closed, 14)
    atr_value = next((v for v in reversed(atr_series) if v is not None), 0.0)

    structure = analyze_market_structure(closed, timeframe=timeframe)
    dealing_range = analyze_premium_discount(closed, structure)
    displacement = detect_displacement(closed, atr_series)

    order_blocks = detect_order_blocks(
        closed,
        atr_series,
        structure,
        timeframe=timeframe,
        existing_zones=(),
    )
    breakers = derive_breaker_blocks(order_blocks, timeframe)
    mitigation_blocks = derive_mitigation_blocks(order_blocks, timeframe)

    fvgs = detect_fair_value_gaps(closed, atr_series, timeframe=timeframe, displacement=displacement)
    ifvgs = derive_ifvgs(fvgs, timeframe)

    pools = detect_liquidity_pools(closed, timeframe=timeframe, atr=atr_value)
    sweeps = detect_sweeps(closed, pools, atr_series=atr_series)
    failed = detect_failed_breakouts(closed, pools)
    patterns = detect_patterns(closed, atr_series)

    notes: list[str] = []
    if forming is not None:
        notes.append("The forming 4H bar is provisional and is excluded from confirmation.")
    if quality.missing_bars:
        notes.append(f"{quality.missing_bars} missing bars detected; structure may be less reliable.")
    if not closed:
        notes.append("No closed candles available.")

    return AnalysisContext(
        symbol=symbol.upper(),
        exchange=exchange.lower(),
        timeframe=timeframe,
        timestamp=now_ms(),
        candles=list(closed),
        forming=forming,
        structure=structure,
        range=dealing_range,
        order_blocks=order_blocks,
        fvgs=fvgs,
        ifvgs=ifvgs,
        breakers=breakers,
        mitigation_blocks=mitigation_blocks,
        pools=pools,
        sweeps=sweeps,
        failed_breakouts=failed,
        patterns=patterns,
        atr=atr_value,
        relative_volume=relative_volume(closed) if closed else 0.0,
        volatility_percentile=volatility_percentile(closed) if closed else 0.5,
        orderbook=orderbook,
        orderflow=orderflow,
        data_quality=quality,
        multi_timeframe=list(multi_timeframe),
        notes=notes,
    )


def quick_bias(candles: Sequence[Candle], timeframe: str = "4h") -> Trend:
    """Lightweight 4H bias used for optional lower-timeframe refinement."""

    structure = analyze_market_structure(list(candles), timeframe=timeframe)
    return structure.trend


def describe_multi_timeframe(
    views: Sequence[tuple[str, Trend, str | None, str]],
) -> list[MultiTimeframeView]:
    """Convert raw LTF summaries into API-ready views."""

    return [
        MultiTimeframeView(
            timeframe=tf,
            trend=trend,
            last_event=event,
            position=position,
            detail=f"{tf} trend {trend.value}" + (f"; last event {event}" if event else ""),
        )
        for tf, trend, event, position in views
    ]
