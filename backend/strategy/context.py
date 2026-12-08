"""Analysis context: every engine output for one symbol/timeframe.

This object is the unit passed from the engines to scoring, trade planning,
signals and the API. It contains *calculated* facts only; nothing is seeded or
fabricated.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from ..core.types import (
    Candle,
    LiquidityPool,
    OrderBookMetrics,
    PatternHit,
    Trend,
    Zone,
)
from ..core.utils import jsonable
from ..market_data.candles import DataQuality
from ..orderbook.orderflow import OrderFlowSnapshot
from ..smc.liquidity_pools import LiquiditySweep
from ..smc.market_structure import MarketStructure
from ..smc.premium_discount import DealingRange


@dataclass(slots=True)
class MultiTimeframeView:
    timeframe: str
    trend: Trend
    last_event: str | None
    position: str
    available: bool = True
    detail: str = ""

    def to_dict(self) -> dict:
        return jsonable(self)


@dataclass(slots=True)
class AnalysisContext:
    symbol: str
    exchange: str
    timeframe: str
    timestamp: int
    candles: list[Candle]
    forming: Candle | None
    structure: MarketStructure
    range: DealingRange
    order_blocks: list[Zone]
    fvgs: list[Zone]
    ifvgs: list[Zone]
    breakers: list[Zone]
    mitigation_blocks: list[Zone]
    pools: list[LiquidityPool]
    sweeps: list[LiquiditySweep]
    failed_breakouts: list[LiquiditySweep]
    patterns: list[PatternHit]
    atr: float
    relative_volume: float
    volatility_percentile: float
    orderbook: OrderBookMetrics | None
    orderflow: OrderFlowSnapshot | None
    data_quality: DataQuality
    multi_timeframe: list[MultiTimeframeView] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def price(self) -> float:
        if self.forming is not None:
            return self.forming.close
        return self.candles[-1].close if self.candles else 0.0

    @property
    def last_closed(self) -> Candle | None:
        return self.candles[-1] if self.candles else None

    def zones(self, kind: str | None = None, direction: Trend | None = None) -> list[Zone]:
        groups = {
            "order_block": self.order_blocks,
            "fvg": self.fvgs,
            "ifvg": self.ifvgs,
            "breaker": self.breakers,
            "mitigation_block": self.mitigation_blocks,
        }
        if kind is not None and kind not in groups:
            return []
        pool = groups[kind] if kind else [z for group in groups.values() for z in group]
        return [
            z
            for z in pool
            if not z.invalidated and (direction is None or z.direction == direction)
        ]

    def to_dict(self, *, max_candles: int = 500) -> dict:
        return {
            "symbol": self.symbol,
            "exchange": self.exchange,
            "timeframe": self.timeframe,
            "timestamp": self.timestamp,
            "price": self.price,
            "candles": [c.to_dict() for c in self.candles[-max_candles:]],
            "forming": self.forming.to_dict() if self.forming else None,
            "structure": self.structure.to_dict(),
            "dealing_range": self.range.to_dict(),
            "order_blocks": [z.to_dict() for z in self.order_blocks[-40:]],
            "fvgs": [z.to_dict() for z in self.fvgs[-40:]],
            "ifvgs": [z.to_dict() for z in self.ifvgs[-20:]],
            "breakers": [z.to_dict() for z in self.breakers[-20:]],
            "mitigation_blocks": [z.to_dict() for z in self.mitigation_blocks[-20:]],
            "pools": [p.to_dict() for p in self.pools[-40:]],
            "sweeps": [s.to_dict() for s in self.sweeps[-10:]],
            "failed_breakouts": [s.to_dict() for s in self.failed_breakouts[-10:]],
            "patterns": [p.to_dict() for p in self.patterns[-12:]],
            "indicators": {
                "atr": round(self.atr, 8),
                "relative_volume": round(self.relative_volume, 3),
                "volatility_percentile": round(self.volatility_percentile, 3),
            },
            "orderbook": self.orderbook.to_dict() if self.orderbook else None,
            "orderflow": self.orderflow.to_dict() if self.orderflow else None,
            "multi_timeframe": [view.to_dict() for view in self.multi_timeframe],
            "data_quality": self.data_quality.to_dict(),
            "notes": list(self.notes),
        }
