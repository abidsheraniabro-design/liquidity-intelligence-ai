"""Event-driven backtester for the 4H SMC strategy.

Bias controls
-------------
* Signals at bar *i* use only bars ``<= i``.
* Orders fill on later bars, never on the signal bar.
* Stop-first is assumed when a bar contains both stop and target.
* Fees and slippage are applied on entry and every partial exit.
* No historical order-book/CVD data is invented. Those factors are excluded and
  the report says so.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence

from ..config import Settings
from ..core.types import Candle, SignalDirection
from ..risk.position_sizing import calculate_position_size
from ..strategy.context import AnalysisContext
from ..strategy.decision_engine import decide
from ..strategy.pipeline import build_analysis
from .metrics import TradeResult, build_report

WINDOW = 500
DEFAULT_ENTRY_VALID_BARS = 3


@dataclass(slots=True)
class PendingOrder:
    signal_id: str
    direction: str
    entry: float
    stop: float
    take_profits: list[tuple[str, float, float]]  # (label, price, allocation)
    placed_index: int
    expires_index: int
    regime: str
    setup_type: str


@dataclass(slots=True)
class OpenTrade:
    direction: str
    entry_index: int
    entry_time: int
    entry: float
    stop: float
    initial_stop: float
    size: float
    take_profits: list[tuple[str, float, float]]
    remaining: float
    realized: float = 0.0
    fees: float = 0.0
    partials: int = 0
    stop_moved_to_breakeven: bool = False
    regime: str = "range"
    setup_type: str = ""

    @property
    def is_long(self) -> bool:
        return self.direction == "LONG"


@dataclass(slots=True)
class _Counters:
    signals: int = 0
    filled: int = 0
    expired: int = 0
    cancelled: int = 0


def _signal_direction(signal) -> str | None:
    if signal.direction == SignalDirection.LONG:
        return "LONG"
    if signal.direction == SignalDirection.SHORT:
        return "SHORT"
    return None


def simulate(
    candles: Sequence[Candle],
    settings: Settings,
    *,
    symbol: str,
    timeframe: str = "4h",
    warmup: int = 200,
    entry_valid_bars: int = DEFAULT_ENTRY_VALID_BARS,
) -> dict[str, Any]:
    """Run the strategy over closed candles and return a full report."""

    closed = [c for c in candles if c.closed]
    if len(closed) <= warmup + 2:
        raise ValueError(f"need more than {warmup + 2} closed candles, got {len(closed)}")

    equity = settings.risk.account_equity
    initial_equity = equity
    equity_curve: list[float] = [equity]
    trades: list[TradeResult] = []
    counters = _Counters()
    pending: PendingOrder | None = None
    trade: OpenTrade | None = None
    no_trade_bars = 0
    fee_rate = settings.risk.taker_fee_pct
    slip = settings.risk.slippage_bps / 10_000.0
    min_rr = max(settings.scoring.min_rr, settings.risk.min_risk_reward)

    def close_trade(exit_price: float, exit_time: int, index: int, reason: str) -> None:
        nonlocal trade, equity
        assert trade is not None
        fraction = trade.remaining
        gross = (
            (exit_price - trade.entry) * trade.size * fraction
            if trade.is_long
            else (trade.entry - exit_price) * trade.size * fraction
        )
        exit_notional = trade.size * exit_price * fraction
        fee = exit_notional * fee_rate
        trade.fees += fee
        trade.realized += gross - fee
        equity += gross - fee
        trade.remaining = 0.0
        risk_amount = abs(trade.entry - trade.initial_stop) * trade.size
        trades.append(
            TradeResult(
                direction=trade.direction,
                entry_time=trade.entry_time,
                exit_time=exit_time,
                entry=round(trade.entry, 8),
                initial_stop=round(trade.initial_stop, 8),
                size=round(trade.size, 8),
                pnl=round(trade.realized, 4),
                fees=round(trade.fees, 4),
                r_multiple=(
                    round(trade.realized / risk_amount, 3) if risk_amount > 0 else 0.0
                ),
                exit_reason=reason,
                regime=trade.regime,
                partials=trade.partials,
                bars_held=index - trade.entry_index,
            )
        )
        equity_curve.append(equity)
        trade = None

    def manage(bar: Candle, index: int) -> None:
        nonlocal trade, equity
        if trade is None:
            return
        long = trade.is_long

        # Gap through the stop is filled at the open, not at the stop.
        if long and bar.open <= trade.stop:
            close_trade(bar.open * (1 - slip), bar.open_time, index, "stop_gap")
            return
        if not long and bar.open >= trade.stop:
            close_trade(bar.open * (1 + slip), bar.open_time, index, "stop_gap")
            return

        # Conservative assumption: the stop is checked before the targets.
        stop_hit = bar.low <= trade.stop if long else bar.high >= trade.stop
        if stop_hit:
            fill = trade.stop * (1 - slip if long else 1 + slip)
            close_trade(fill, bar.open_time, index, "stop_loss")
            return

        for label, price, allocation in list(trade.take_profits):
            if trade is None:
                break
            reached = bar.high >= price if long else bar.low <= price
            if not reached:
                continue
            fill = max(bar.open, price) if long else min(bar.open, price)
            fraction = min(allocation, trade.remaining)
            if fraction <= 0:
                continue
            gross = (
                (fill - trade.entry) * trade.size * fraction
                if long
                else (trade.entry - fill) * trade.size * fraction
            )
            fee = trade.size * fill * fraction * fee_rate
            trade.fees += fee
            trade.realized += gross - fee
            equity += gross - fee
            equity_curve.append(equity)
            trade.partials += 1
            trade.remaining -= fraction
            trade.take_profits = [
                tp for tp in trade.take_profits if tp[0] != label
            ]
            if not trade.stop_moved_to_breakeven:
                trade.stop = trade.entry
                trade.stop_moved_to_breakeven = True
            if trade.remaining <= 1e-9:
                risk_amount = abs(trade.entry - trade.initial_stop) * trade.size
                trades.append(
                    TradeResult(
                        direction=trade.direction,
                        entry_time=trade.entry_time,
                        exit_time=bar.open_time,
                        entry=round(trade.entry, 8),
                        initial_stop=round(trade.initial_stop, 8),
                        size=round(trade.size, 8),
                        pnl=round(trade.realized, 4),
                        fees=round(trade.fees, 4),
                        r_multiple=(
                            round(trade.realized / risk_amount, 3)
                            if risk_amount > 0
                            else 0.0
                        ),
                        exit_reason=f"take_profit_{label.lower()}",
                        regime=trade.regime,
                        partials=trade.partials,
                        bars_held=index - trade.entry_index,
                    )
                )
                trade = None

    for i in range(warmup, len(closed)):
        bar = closed[i]

        if trade is not None:
            manage(bar, i)
            if trade is not None:
                continue

        # A pending limit order is only reachable on bars after placement.
        if pending is not None:
            if i > pending.expires_index:
                counters.expired += 1
                pending = None
            else:
                long = pending.direction == "LONG"
                filled = bar.low <= pending.entry if long else bar.high >= pending.entry
                if not filled:
                    if i >= pending.expires_index:
                        counters.expired += 1
                        pending = None
                else:
                    raw_entry = (
                        min(bar.open, pending.entry)
                        if long
                        else max(bar.open, pending.entry)
                    )
                    entry = raw_entry * (1 + slip) if long else raw_entry * (1 - slip)
                    risk_per_unit = abs(entry - pending.stop)
                    if risk_per_unit <= 0:
                        counters.cancelled += 1
                        pending = None
                        continue
                    try:
                        size_result = calculate_position_size(
                            entry=entry,
                            stop_loss=pending.stop,
                            direction=pending.direction,
                            equity=equity,
                            risk_pct=settings.risk.risk_per_trade_pct,
                            config=settings.risk,
                            maker_entry=True,
                        )
                    except Exception:
                        counters.cancelled += 1
                        pending = None
                        continue
                    rr = (
                        abs(pending.take_profits[0][1] - entry) / risk_per_unit
                        if pending.take_profits
                        else 0.0
                    )
                    if rr < min_rr or size_result.position_size <= 0:
                        counters.cancelled += 1
                        pending = None
                        continue
                    entry_fee = size_result.notional * settings.risk.maker_fee_pct
                    equity -= entry_fee
                    trade = OpenTrade(
                        direction=pending.direction,
                        entry_index=i,
                        entry_time=bar.open_time,
                        entry=entry,
                        stop=pending.stop,
                        initial_stop=pending.stop,
                        size=size_result.position_size,
                        take_profits=list(pending.take_profits),
                        remaining=1.0,
                        fees=entry_fee,
                        realized=-entry_fee,
                        regime=pending.regime,
                        setup_type=pending.setup_type,
                    )
                    counters.filled += 1
                    pending = None
                    continue

        if trade is not None or pending is not None:
            continue

        # Build context using only data up to and including this bar.
        window_start = max(0, i - WINDOW + 1)
        window = closed[window_start : i + 1]
        ctx: AnalysisContext = build_analysis(
            symbol=symbol,
            exchange=settings.exchange,
            timeframe=timeframe,
            candles=window,
            settings=settings,
        )
        signal = decide(ctx, settings)
        direction = _signal_direction(signal)
        if direction is None or signal.plan is None or not signal.plan.take_profits:
            no_trade_bars += 1
            continue
        plan = signal.plan
        counters.signals += 1
        pending = PendingOrder(
            signal_id=signal.id,
            direction=direction,
            entry=plan.entry_reference,
            stop=plan.stop_loss,
            take_profits=[(tp.label, tp.price, tp.allocation) for tp in plan.take_profits],
            placed_index=i,
            expires_index=i + entry_valid_bars,
            regime=ctx.structure.trend.value,
            setup_type=signal.setup_type,
        )

    # Close anything still open at the end of data.
    if trade is not None:
        last = closed[-1]
        close_trade(last.close, last.close_time or last.open_time, len(closed) - 1, "end_of_data")
    if pending is not None:
        counters.expired += 1

    report = build_report(trades, equity_curve, initial_equity=initial_equity)
    report.update(
        {
            "symbol": symbol.upper(),
            "timeframe": timeframe,
            "bars": len(closed),
            "warmup": warmup,
            "start_time": closed[0].open_time,
            "end_time": closed[-1].open_time,
            "initial_equity": initial_equity,
            "counts": {
                "signals_generated": counters.signals,
                "orders_filled": counters.filled,
                "orders_expired": counters.expired,
                "orders_cancelled": counters.cancelled,
                "no_trade_bars": no_trade_bars,
            },
            "assumptions": {
                "entry": "limit at the plan entry reference, valid for "
                + str(entry_valid_bars)
                + " bars",
                "fills": "only when price trades through the limit; stop-first if SL and TP share a bar",
                "fees": f"taker {fee_rate:.4%} on exits, maker on entry",
                "slippage_bps": settings.risk.slippage_bps,
                "risk_per_trade": settings.risk.risk_per_trade_pct,
                "min_rr": min_rr,
                "min_score": settings.scoring.min_score,
                "partials": "TP1 50%, TP2 30%, TP3 remainder; stop to break-even after TP1",
            },
            "notes": [
                "Backtest uses closed candles only and evaluates the signal before the entry bar.",
                "Historical order-book depth and CVD are not available; those factors are excluded, not simulated.",
                "Performance on one symbol/timeframe is a sample, not proof of future results.",
            ],
            "disclaimer": (
                "Hypothetical results. Fees and slippage are modelled but real fills, funding and "
                "liquidity gaps can differ. Not financial advice."
            ),
        }
    )
    return report
