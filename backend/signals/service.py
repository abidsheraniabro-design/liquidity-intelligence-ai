"""Signal lifecycle and market-event alerts.

The decision engine is stateless: it answers "what is valid now". This service
adds memory: it tracks the last active setup, marks it invalidated when price
breaks its stop or structure flips, and emits deduplicated events for the feed.
"""

from __future__ import annotations

import threading
from collections import deque
from typing import Deque, Iterable

from ..config import Settings
from ..core.types import AlertEvent, Signal, SignalDirection, Trend
from ..core.utils import now_ms
from ..strategy.context import AnalysisContext


class SignalService:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._lock = threading.RLock()
        self.latest: dict[str, Signal] = {}
        self.active: dict[str, Signal] = {}
        self.history: Deque[Signal] = deque(maxlen=500)
        self._entry_hit: set[str] = set()
        self._tp_hits: dict[str, set[str]] = {}
        self._structure_seen: dict[str, set[tuple[int, str]]] = {}
        self._sweep_seen: dict[str, set[tuple[int, float]]] = {}
        self._fvg_seen: dict[str, set[tuple[int, str]]] = {}
        self._ob_seen: dict[str, set[tuple[int, str]]] = {}
        self._wall_seen: dict[str, set[tuple[str, float]]] = {}
        self._last_imbalance: dict[str, float] = {}

    # ------------------------------------------------------------------ #
    # Main entry point
    # ------------------------------------------------------------------ #
    def process(self, ctx: AnalysisContext, signal: Signal) -> list[AlertEvent]:
        events: list[AlertEvent] = []
        with self._lock:
            previous_active = self.active.get(ctx.symbol)
            price = ctx.price

            if previous_active is not None and previous_active.plan is not None:
                events.extend(self._manage_active(ctx, previous_active, price))

            self.latest[ctx.symbol] = signal

            if previous_active is not None and signal.direction in (
                SignalDirection.LONG,
                SignalDirection.SHORT,
            ):
                if signal.direction != previous_active.direction:
                    prior_direction = previous_active.direction
                    previous_active.direction = SignalDirection.INVALIDATED
                    previous_active.invalidation = list(previous_active.invalidation) + [
                        "Opposite setup confirmed before the prior trade completed."
                    ]
                    self.history.append(previous_active)
                    events.append(
                        AlertEvent(
                            kind="signal_flipped",
                            severity="warning",
                            symbol=ctx.symbol,
                            message=(
                                f"Setup flipped from {prior_direction.value} to "
                                f"{signal.direction.value}; prior setup invalidated."
                            ),
                            timestamp=now_ms(),
                        )
                    )
                    self.active.pop(ctx.symbol, None)

            if signal.direction in (SignalDirection.LONG, SignalDirection.SHORT):
                existing = self.active.get(ctx.symbol)
                if existing is not None and self._same_setup(existing, signal):
                    # Same structural setup, refreshed data: keep the identity so
                    # alerts and lifecycle state are not duplicated every poll.
                    signal.id = existing.id
                elif existing is None or existing.id != signal.id:
                    self.active[ctx.symbol] = signal
                    self.history.append(signal)
                    events.append(
                        AlertEvent(
                            kind=f"signal_{signal.direction.value.lower()}",
                            severity="info",
                            symbol=ctx.symbol,
                            message=(
                                f"{signal.direction.value} setup on {signal.symbol} {signal.timeframe}: "
                                f"score {signal.score:.1f}, entry {signal.plan.entry_reference:g}"
                                if signal.plan
                                else f"{signal.direction.value} setup"
                            ),
                            timestamp=signal.timestamp,
                            payload={
                                "signal_id": signal.id,
                                "grade": signal.grade,
                                "entry": signal.plan.entry_reference if signal.plan else None,
                                "stop": signal.plan.stop_loss if signal.plan else None,
                            },
                        )
                    )
                    if signal.plan and signal.plan.entry_low <= price <= signal.plan.entry_high:
                        if signal.id not in self._entry_hit:
                            self._entry_hit.add(signal.id)
                            events.append(
                                AlertEvent(
                                    kind="entry_triggered",
                                    severity="info",
                                    symbol=ctx.symbol,
                                    message=(
                                        f"Price is inside the {signal.direction.value} entry zone "
                                        f"({signal.plan.entry_low:g}–{signal.plan.entry_high:g})."
                                    ),
                                    timestamp=now_ms(),
                                )
                            )

            events.extend(self._market_events(ctx))
            return events

    # ------------------------------------------------------------------ #
    # Helpers
    # ------------------------------------------------------------------ #
    @staticmethod
    def _same_setup(existing: Signal, new: Signal) -> bool:
        if existing.direction != new.direction:
            return False
        if existing.setup_type != new.setup_type:
            return False
        old_plan, new_plan = existing.plan, new.plan
        if old_plan is None or new_plan is None:
            return old_plan is new_plan
        scale = max(abs(old_plan.entry_reference), 1e-9)
        entry_close = abs(old_plan.entry_reference - new_plan.entry_reference) / scale < 0.002
        stop_close = abs(old_plan.stop_loss - new_plan.stop_loss) / scale < 0.003
        return entry_close and stop_close

    # ------------------------------------------------------------------ #
    # Active trade supervision
    # ------------------------------------------------------------------ #
    def _manage_active(
        self,
        ctx: AnalysisContext,
        active: Signal,
        price: float,
    ) -> list[AlertEvent]:
        events: list[AlertEvent] = []
        plan = active.plan
        assert plan is not None
        long = active.direction == SignalDirection.LONG

        stop_hit = price <= plan.stop_loss if long else price >= plan.stop_loss
        if stop_hit:
            direction_label = active.direction.value
            active.direction = SignalDirection.INVALIDATED
            active.invalidation = list(active.invalidation) + [
                f"Price {price:g} reached the structural stop {plan.stop_loss:g}."
            ]
            self.history.append(active)
            self.active.pop(ctx.symbol, None)
            events.append(
                AlertEvent(
                    kind="stop_loss_reached",
                    severity="critical",
                    symbol=ctx.symbol,
                    message=(
                        f"Stop-loss reached on the {direction_label} setup at {plan.stop_loss:g}. "
                        "The setup is invalidated; no stop was widened."
                    ),
                    timestamp=now_ms(),
                    payload={"signal_id": active.id},
                )
            )
            return events

        # Structural invalidation: a new CHoCH against the active direction.
        choch = ctx.structure.last_choch
        if choch is not None and choch.direction != (
            Trend.BULLISH if long else Trend.BEARISH
        ):
            if choch.confirmed_index >= len(ctx.candles) - 2:
                active.direction = SignalDirection.INVALIDATED
                active.invalidation = list(active.invalidation) + [
                    f"4H {choch.kind} at {choch.price:g} against the position."
                ]
                self.history.append(active)
                self.active.pop(ctx.symbol, None)
                events.append(
                    AlertEvent(
                        kind="structure_invalidated",
                        severity="warning",
                        symbol=ctx.symbol,
                        message=(
                            f"4H {choch.kind} invalidated the {active.direction.value} setup."
                        ),
                        timestamp=now_ms(),
                        payload={"signal_id": active.id},
                    )
                )
                return events

        hits = self._tp_hits.setdefault(active.id, set())
        for tp in plan.take_profits:
            reached = price >= tp.price if long else price <= tp.price
            if reached and tp.label not in hits:
                hits.add(tp.label)
                events.append(
                    AlertEvent(
                        kind=f"take_profit_{tp.label.lower()}",
                        severity="info",
                        symbol=ctx.symbol,
                        message=(
                            f"{tp.label} reached at {tp.price:g} on the {active.direction.value} setup."
                        ),
                        timestamp=now_ms(),
                        payload={"signal_id": active.id, "rr": tp.rr},
                    )
                )
        if plan.entry_low <= price <= plan.entry_high and active.id not in self._entry_hit:
            self._entry_hit.add(active.id)
            events.append(
                AlertEvent(
                    kind="entry_triggered",
                    severity="info",
                    symbol=ctx.symbol,
                    message=(
                        f"Price entered the {active.direction.value} zone "
                        f"({plan.entry_low:g}–{plan.entry_high:g})."
                    ),
                    timestamp=now_ms(),
                    payload={"signal_id": active.id},
                )
            )
        return events

    # ------------------------------------------------------------------ #
    # Market observation events (deduplicated)
    # ------------------------------------------------------------------ #
    def _market_events(self, ctx: AnalysisContext) -> list[AlertEvent]:
        events: list[AlertEvent] = []
        symbol = ctx.symbol
        last_index = len(ctx.candles) - 1
        structure_seen = self._structure_seen.setdefault(symbol, set())

        for event in ctx.structure.events:
            if event.kind not in {"BOS", "CHoCH", "MSS"}:
                continue
            key = (event.index, event.kind)
            if key in structure_seen:
                continue
            structure_seen.add(key)
            if event.index >= last_index - 1:
                events.append(
                    AlertEvent(
                        kind=f"{event.kind.lower()}_confirmed",
                        severity="info",
                        symbol=symbol,
                        message=f"4H {event.kind} {event.direction.value} at {event.price:g}.",
                        timestamp=now_ms(),
                        payload={"index": event.index, "price": event.price},
                    )
                )
        if len(structure_seen) > 400:
            self._structure_seen[symbol] = set(sorted(structure_seen)[-200:])

        sweep_seen = self._sweep_seen.setdefault(symbol, set())
        for sweep in ctx.sweeps:
            key = (sweep.index, sweep.pool.price)
            if key in sweep_seen:
                continue
            sweep_seen.add(key)
            if sweep.index >= last_index - 1:
                events.append(
                    AlertEvent(
                        kind="liquidity_sweep",
                        severity="info",
                        symbol=symbol,
                        message=(
                            f"{sweep.pool.side.value.replace('_', '-')} liquidity at "
                            f"{sweep.pool.price:g} swept on 4H."
                        ),
                        timestamp=now_ms(),
                        payload={"reversed": sweep.reversed, "index": sweep.index},
                    )
                )

        fvg_seen = self._fvg_seen.setdefault(symbol, set())
        for gap in ctx.fvgs:
            key = (gap.index, gap.direction.value)
            if key in fvg_seen:
                continue
            fvg_seen.add(key)
            if gap.index >= last_index - 1 and not gap.invalidated:
                events.append(
                    AlertEvent(
                        kind="fvg_formed",
                        severity="info",
                        symbol=symbol,
                        message=(
                            f"{gap.direction.value} FVG formed at {gap.bottom:g}–{gap.top:g}."
                        ),
                        timestamp=now_ms(),
                        payload={"index": gap.index, "strength": gap.strength},
                    )
                )

        ob_seen = self._ob_seen.setdefault(symbol, set())
        price = ctx.price
        for zone in ctx.order_blocks:
            if not zone.contains(price):
                continue
            key = (zone.index, zone.direction.value)
            if key in ob_seen:
                continue
            ob_seen.add(key)
            events.append(
                AlertEvent(
                    kind="order_block_touch",
                    severity="info",
                    symbol=symbol,
                    message=(
                        f"Price is testing a {zone.direction.value} order block "
                        f"({zone.bottom:g}–{zone.top:g})."
                    ),
                    timestamp=now_ms(),
                    payload={"index": zone.index, "strength": zone.strength},
                )
            )
        if len(ob_seen) > 300:
            self._ob_seen[symbol] = set(sorted(ob_seen)[-150:])

        metrics = ctx.orderbook
        if metrics is not None and metrics.status == "live":
            previous = self._last_imbalance.get(symbol)
            if abs(metrics.imbalance) >= 0.35 and (
                previous is None or (previous > 0) != (metrics.imbalance > 0) or abs(metrics.imbalance - previous) > 0.25
            ):
                events.append(
                    AlertEvent(
                        kind="orderbook_imbalance",
                        severity="warning",
                        symbol=symbol,
                        message=(
                            f"Displayed {metrics.pressure} imbalance {metrics.imbalance:+.2f} "
                            f"across {int(metrics.depth_window)} levels."
                        ),
                        timestamp=now_ms(),
                    )
                )
            self._last_imbalance[symbol] = metrics.imbalance

            wall_seen = self._wall_seen.setdefault(symbol, set())
            for wall in metrics.walls:
                key = (wall.side, wall.price)
                if key in wall_seen:
                    continue
                wall_seen.add(key)
                events.append(
                    AlertEvent(
                        kind="liquidity_wall",
                        severity="info",
                        symbol=symbol,
                        message=(
                            f"{wall.side} wall {wall.quantity:g} @ {wall.price:g} "
                            f"(~{wall.notional:,.0f} notional)."
                        ),
                        timestamp=now_ms(),
                        payload=wall.to_dict(),
                    )
                )
            if len(wall_seen) > 400:
                self._wall_seen[symbol] = set(sorted(wall_seen)[-200:])
        return events

    # ------------------------------------------------------------------ #
    # Reads
    # ------------------------------------------------------------------ #
    def snapshot(self) -> dict:
        with self._lock:
            return {
                "latest": {s: sig.to_dict() for s, sig in self.latest.items()},
                "active": {s: sig.to_dict() for s, sig in self.active.items()},
                "history": [sig.to_dict() for sig in list(self.history)[-50:]],
            }
