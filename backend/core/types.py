"""Domain types shared by the analysis engines, API and dashboard.

These are deliberately plain dataclasses: the quant engines must stay usable
without a web framework, an ORM or a specific serialisation library. The API
layer converts them with :func:`backend.core.utils.jsonable`.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from .utils import jsonable, safe_div


class Trend(str, Enum):
    BULLISH = "bullish"
    BEARISH = "bearish"
    RANGE = "range"


class SwingKind(str, Enum):
    HIGH = "high"
    LOW = "low"


class SwingLabel(str, Enum):
    HH = "HH"
    HL = "HL"
    LH = "LH"
    LL = "LL"


class StructureKind(str, Enum):
    BOS = "BOS"
    CHOCH = "CHoCH"
    MSS = "MSS"


class ZoneKind(str, Enum):
    ORDER_BLOCK = "order_block"
    FVG = "fvg"
    IFVG = "ifvg"
    BREAKER = "breaker"
    MITIGATION_BLOCK = "mitigation_block"


class PoolSide(str, Enum):
    BUY_SIDE = "buy_side"
    SELL_SIDE = "sell_side"


class PoolKind(str, Enum):
    EQUAL_HIGHS = "equal_highs"
    EQUAL_LOWS = "equal_lows"
    SWING_HIGH = "swing_high"
    SWING_LOW = "swing_low"
    PDH = "previous_day_high"
    PDL = "previous_day_low"
    PWH = "previous_week_high"
    PWL = "previous_week_low"
    INTERNAL = "internal"
    EXTERNAL = "external"


class SignalDirection(str, Enum):
    LONG = "LONG"
    SHORT = "SHORT"
    WAIT = "WAIT"
    INVALIDATED = "INVALIDATED"


@dataclass(slots=True, frozen=True)
class Candle:
    """A single OHLCV bar.

    ``closed`` is ``False`` only for the currently forming bar. Confirmed
    structural analysis must use closed candles exclusively; the forming bar is
    displayed as provisional and never used to confirm a signal.
    """

    open_time: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    close_time: int = 0
    closed: bool = True
    trades: int = 0
    quote_volume: float = 0.0

    @property
    def range(self) -> float:
        return max(0.0, self.high - self.low)

    @property
    def body(self) -> float:
        return abs(self.close - self.open)

    @property
    def upper_wick(self) -> float:
        return max(0.0, self.high - max(self.open, self.close))

    @property
    def lower_wick(self) -> float:
        return max(0.0, min(self.open, self.close) - self.low)

    @property
    def is_bullish(self) -> bool:
        return self.close > self.open

    @property
    def is_bearish(self) -> bool:
        return self.close < self.open

    @property
    def is_doji(self) -> bool:
        return self.range > 0 and self.body <= 0.1 * self.range

    @property
    def mid(self) -> float:
        return (self.high + self.low) / 2.0

    def to_dict(self) -> dict[str, Any]:
        return jsonable(self)


@dataclass(slots=True, frozen=True)
class Swing:
    """A confirmed swing pivot and the bar that confirmed it."""

    index: int
    price: float
    time: int
    kind: SwingKind
    confirmed_index: int
    label: SwingLabel | None = None

    def to_dict(self) -> dict[str, Any]:
        return jsonable(self)


@dataclass(slots=True)
class StructureEvent:
    """A structural label or break event (HH/HL/LH/LL/BOS/CHoCH/MSS)."""

    kind: str
    direction: Trend
    index: int
    time: int
    price: float
    confirmed_index: int
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return jsonable(self)


@dataclass(slots=True)
class Zone:
    """An order block, fair value gap or derived zone.

    Every zone carries its formation metadata, confirmation and mitigation
    state plus the condition that invalidates it. This makes the UI explainable
    instead of drawing unexplained rectangles.
    """

    kind: ZoneKind
    direction: Trend
    top: float
    bottom: float
    index: int
    time: int
    timeframe: str
    confirmed: bool = True
    mitigated: bool = False
    invalidated: bool = False
    strength: float = 0.5
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def mid(self) -> float:
        return (self.top + self.bottom) / 2.0

    @property
    def height(self) -> float:
        return max(0.0, self.top - self.bottom)

    def contains(self, price: float) -> bool:
        return self.bottom <= price <= self.top

    def overlap_ratio(self, other: "Zone") -> float:
        """Fraction of *this* zone covered by ``other``."""

        if self.height <= 0:
            return 0.0
        overlap = min(self.top, other.top) - max(self.bottom, other.bottom)
        return max(0.0, overlap) / self.height

    def to_dict(self) -> dict[str, Any]:
        return jsonable(self)


@dataclass(slots=True)
class LiquidityPool:
    """A price area where resting stop orders are expected to cluster."""

    side: PoolSide
    kind: PoolKind
    price: float
    low: float
    high: float
    index: int
    time: int
    touches: int = 1
    timeframe: str = "4h"
    swept: bool = False
    swept_index: int | None = None
    swept_time: int | None = None
    internal: bool = False
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def mid(self) -> float:
        return (self.low + self.high) / 2.0

    def contains(self, price: float) -> bool:
        return self.low <= price <= self.high

    def to_dict(self) -> dict[str, Any]:
        return jsonable(self)


@dataclass(slots=True)
class PatternHit:
    """A candlestick pattern detected on a closed bar."""

    kind: str
    direction: Trend
    index: int
    time: int
    strength: float
    price_low: float
    price_high: float
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return jsonable(self)


@dataclass(slots=True)
class DepthLevel:
    price: float
    quantity: float
    notional: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return jsonable(self)


@dataclass(slots=True)
class WallObservation:
    """One detected order-book wall, tracked over time.

    A wall is an *observable order-book event*. It is never labelled as
    institutional activity. ``spoof_score`` is a transparent heuristic that
    requires zero or near-zero executions at the level while the order
    disappears quickly; it is not a verdict.
    """

    side: str
    price: float
    quantity: float
    notional: float
    first_seen: int
    last_seen: int
    appearances: int = 1
    best_quantity: float = 0.0
    replenishments: int = 0
    disappeared_at: int | None = None
    persistence_ms: int = 0
    spoof_score: float = 0.0
    status: str = "active"
    filled_quantity: float = 0.0

    @property
    def is_active(self) -> bool:
        return self.status == "active"

    def to_dict(self) -> dict[str, Any]:
        return jsonable(self)


@dataclass(slots=True)
class OrderBookMetrics:
    """Derived metrics for one order-book snapshot.

    ``status`` is one of ``live``, ``stale``, ``syncing`` or ``unavailable``.
    The API never returns invented depth: when the status is not ``live`` the
    consumers must treat the numbers as unavailable.
    """

    exchange: str
    symbol: str
    timestamp: int
    status: str = "live"
    best_bid: float | None = None
    best_ask: float | None = None
    mid: float | None = None
    spread: float | None = None
    spread_bps: float | None = None
    bid_volume: float = 0.0
    ask_volume: float = 0.0
    bid_notional: float = 0.0
    ask_notional: float = 0.0
    imbalance: float = 0.0
    depth_imbalance_pct: float = 0.0
    pressure: str = "balanced"
    concentration: float = 0.0
    depth_window: float = 0.0
    levels: int = 0
    walls: list[WallObservation] = field(default_factory=list)
    last_update_id: int | None = None
    sequence_ok: bool = True
    message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return jsonable(self)


@dataclass(slots=True)
class ScoreFactor:
    """One transparent component of the rule-based decision score.

    ``score`` is 0..1 where 1 means the factor fully supports the evaluated
    direction. ``available`` is False when the input data is missing; such a
    factor contributes zero and is reported as missing, never guessed.
    """

    key: str
    label: str
    weight: float
    score: float
    passed: bool
    detail: str
    available: bool = True
    required: bool = False

    def to_dict(self) -> dict[str, Any]:
        return jsonable(self)


@dataclass(slots=True)
class TakeProfit:
    label: str
    price: float
    rr: float
    source: str
    allocation: float

    def to_dict(self) -> dict[str, Any]:
        return jsonable(self)


@dataclass(slots=True)
class TradePlan:
    direction: SignalDirection
    entry_low: float
    entry_high: float
    entry_reference: float
    stop_loss: float
    take_profits: list[TakeProfit] = field(default_factory=list)
    risk_reward: float = 0.0
    risk_per_unit: float = 0.0
    position_size: float = 0.0
    position_notional: float = 0.0
    risk_amount: float = 0.0
    risk_pct: float = 0.0
    fees_estimate: float = 0.0
    slippage_estimate: float = 0.0
    liquidation_price: float | None = None
    liquidation_distance_pct: float | None = None
    invalidation: list[str] = field(default_factory=list)
    management: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def entry_mid(self) -> float:
        return (self.entry_low + self.entry_high) / 2.0

    @property
    def reward_risk(self) -> float:
        return safe_div(abs(self.take_profits[0].price - self.entry_reference), self.risk_per_unit, 0.0)

    def to_dict(self) -> dict[str, Any]:
        return jsonable(self)


@dataclass(slots=True)
class Signal:
    """The final, explainable output of the decision engine."""

    id: str
    symbol: str
    exchange: str
    timeframe: str
    direction: SignalDirection
    score: float
    grade: str
    timestamp: int
    bias: Trend
    bias_reason: str
    setup_type: str
    plan: TradePlan | None
    coverage: float = 0.0
    factors: list[ScoreFactor] = field(default_factory=list)
    passed_conditions: list[str] = field(default_factory=list)
    failed_conditions: list[str] = field(default_factory=list)
    invalidation: list[str] = field(default_factory=list)
    explanation: str = ""
    data_quality: dict[str, Any] = field(default_factory=dict)
    provisional: bool = False
    disclaimer: str = (
        "Rule-based research output. A weighted score is not a calibrated probability "
        "of winning. No statement here is financial advice."
    )

    def to_dict(self) -> dict[str, Any]:
        return jsonable(self)


@dataclass(slots=True)
class AlertEvent:
    kind: str
    severity: str
    symbol: str
    message: str
    timestamp: int
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return jsonable(self)
