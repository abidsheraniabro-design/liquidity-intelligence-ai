"""Live engine: exchange streams -> analysis -> signals -> dashboard/alerts.

One instance owns the market-data service, the signal lifecycle, the risk guard,
the persistence layer and the event bus. It is deliberately framework-agnostic so
the same engine can run under FastAPI, a CLI or tests.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any

from .alerts.dispatcher import AlertDispatcher
from .config import Settings
from .core.errors import DataUnavailableError, ExchangeError, SequenceGapError
from .core.types import AlertEvent
from .core.utils import jsonable, now_ms
from .database.store import Database
from .market_data.service import MarketDataService
from .orderbook.orderflow import Trade
from .risk.limits import RiskGuard
from .signals.service import SignalService
from .strategy.context import AnalysisContext
from .strategy.decision_engine import decide
from .websocket.manager import EventBus

logger = logging.getLogger(__name__)


class LiveEngine:
    def __init__(
        self,
        settings: Settings,
        *,
        service: MarketDataService | None = None,
        bus: EventBus | None = None,
        database: Database | None = None,
    ) -> None:
        self.settings = settings
        self.service = service or MarketDataService(settings)
        self.bus = bus or EventBus()
        self.db = database or Database(settings.database_path)
        self.signals = SignalService(settings)
        self.alerts = AlertDispatcher(settings.alerts)
        self.risk = RiskGuard(settings.risk)
        self._tasks: list[asyncio.Task] = []
        self._stop = asyncio.Event()
        self._analysis_locks: dict[str, asyncio.Lock] = {}
        self._analysis_pending: set[str] = set()
        self.last_context: dict[str, AnalysisContext] = {}
        self.last_signal: dict[str, Any] = {}
        self.started_at: int | None = None
        self.last_error = ""
        self.analysis_count = 0
        self.ws_connected: dict[str, bool] = {}
        self._last_depth_broadcast: dict[str, float] = {}
        self._last_depth_payload: dict[str, str] = {}
        self._last_quotes_broadcast = 0.0

    # ------------------------------------------------------------------ #
    # Lifecycle
    # ------------------------------------------------------------------ #
    async def start(self) -> None:
        if self._tasks:
            return
        self.started_at = now_ms()
        self._stop.clear()
        logger.info("starting live engine for %s", ", ".join(self.settings.watchlist))
        # Warm the caches before the first dashboard poll.
        for symbol in self.settings.watchlist:
            try:
                await self.service.refresh_candles(symbol, "4h")
                await self.service.seed_trades(symbol)
            except (ExchangeError, DataUnavailableError) as exc:
                logger.warning("warm-up failed for %s: %s", symbol, exc)
                self.last_error = str(exc)
        self._tasks.append(asyncio.create_task(self._poll_loop(), name="poll-loop"))
        if self.settings.ws_enabled:
            for symbol in self.settings.watchlist:
                self._tasks.append(
                    asyncio.create_task(self._stream_loop(symbol), name=f"ws-{symbol}")
                )

    async def stop(self) -> None:
        self._stop.set()
        for task in self._tasks:
            task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)
        self._tasks.clear()
        await self.service.close()
        self.db.close()
        logger.info("live engine stopped")

    # ------------------------------------------------------------------ #
    # Analysis
    # ------------------------------------------------------------------ #
    def _lock(self, symbol: str) -> asyncio.Lock:
        if symbol not in self._analysis_locks:
            self._analysis_locks[symbol] = asyncio.Lock()
        return self._analysis_locks[symbol]

    async def analyze(
        self,
        symbol: str,
        *,
        broadcast: bool = True,
        reason: str = "poll",
    ) -> tuple[AnalysisContext, Any] | None:
        symbol = symbol.upper()
        async with self._lock(symbol):
            try:
                self.risk.set_open_positions(len(self.signals.active))
                ctx = await self.service.build_context(symbol)
                spread_bps = None
                if ctx.orderbook is not None and ctx.orderbook.spread_bps is not None:
                    spread_bps = ctx.orderbook.spread_bps
                risk_decision = self.risk.evaluate(
                    equity=self.settings.risk.account_equity,
                    spread_bps=spread_bps,
                )
                signal = decide(ctx, self.settings, risk_guard=self.risk, risk_decision=risk_decision)
                events = self.signals.process(ctx, signal)
                self.last_context[symbol] = ctx
                self.last_signal[symbol] = signal
                self.analysis_count += 1
                self.db.save_signal(signal)
                for event in events:
                    self.db.save_alert(event)
                await self.alerts.dispatch(events)
                if broadcast:
                    await self._broadcast_analysis(ctx, signal, events, reason)
                return ctx, signal
            except (ExchangeError, DataUnavailableError) as exc:
                self.last_error = str(exc)
                logger.warning("analysis failed for %s: %s", symbol, exc)
                return None
            except Exception as exc:  # keep the loop alive, surface the error
                self.last_error = f"{type(exc).__name__}: {exc}"
                logger.exception("unexpected analysis error for %s", symbol)
                return None

    async def _broadcast_analysis(self, ctx: AnalysisContext, signal, events, reason: str) -> None:
        await self.bus.publish(
            {
                "type": "signal",
                "symbol": ctx.symbol,
                "timestamp": ctx.timestamp,
                "reason": reason,
                "signal": signal.to_dict(),
            }
        )
        compact = {
            "type": "analysis",
            "symbol": ctx.symbol,
            "exchange": ctx.exchange,
            "timeframe": ctx.timeframe,
            "timestamp": ctx.timestamp,
            "price": ctx.price,
            "structure": ctx.structure.to_dict(),
            "dealing_range": ctx.range.to_dict(),
            "order_blocks": [z.to_dict() for z in ctx.order_blocks[-20:]],
            "fvgs": [z.to_dict() for z in ctx.fvgs[-20:]],
            "ifvgs": [z.to_dict() for z in ctx.ifvgs[-10:]],
            "breakers": [z.to_dict() for z in ctx.breakers[-10:]],
            "pools": [p.to_dict() for p in ctx.pools[-25:]],
            "sweeps": [s.to_dict() for s in ctx.sweeps[-5:]],
            "patterns": [p.to_dict() for p in ctx.patterns[-6:]],
            "indicators": {
                "atr": ctx.atr,
                "relative_volume": ctx.relative_volume,
                "volatility_percentile": ctx.volatility_percentile,
            },
            "multi_timeframe": [v.to_dict() for v in ctx.multi_timeframe],
            "data_quality": ctx.data_quality.to_dict(),
            "notes": ctx.notes,
            "orderflow": ctx.orderflow.to_dict() if ctx.orderflow else None,
        }
        await self.bus.publish(compact)
        for event in events:
            await self.bus.publish({"type": "alert", "alert": event.to_dict()})

    async def snapshot(self, symbol: str | None = None) -> dict[str, Any]:
        """Initial payload for a dashboard connection."""

        symbol = (symbol or self.settings.symbol).upper()
        ctx = self.last_context.get(symbol)
        signal = self.last_signal.get(symbol)
        if ctx is None:
            result = await self.analyze(symbol, broadcast=False, reason="snapshot")
            if result:
                ctx, signal = result
        book = self.service.book_for(symbol)
        orderbook = None
        if book.ready:
            orderbook = self.service.depth_engine.payload(
                book, depth=min(50, self.settings.orderbook.levels)
            )
        return {
            "type": "snapshot",
            "timestamp": now_ms(),
            "symbol": symbol,
            "analysis": jsonable(ctx.to_dict()) if ctx else None,
            "signal": signal.to_dict() if signal else None,
            "orderbook": orderbook,
            "orderflow": self.service.flow_for(symbol).snapshot().to_dict(),
            "signals": self.signals.snapshot(),
            "quotes": await self.service.watchlist_quotes(),
            "health": self.health(),
        }

    # ------------------------------------------------------------------ #
    # Polling
    # ------------------------------------------------------------------ #
    async def _poll_loop(self) -> None:
        semaphore = asyncio.Semaphore(2)

        async def run(symbol: str) -> None:
            async with semaphore:
                ws_live = self.ws_connected.get(symbol, False)
                if not ws_live:
                    try:
                        await self.service.refresh_orderbook(symbol)
                    except ExchangeError as exc:
                        logger.debug("REST depth refresh failed for %s: %s", symbol, exc)
                await self.analyze(symbol, reason="poll")

        while not self._stop.is_set():
            try:
                await asyncio.gather(*(run(symbol) for symbol in self.settings.watchlist))
                quotes = await self.service.watchlist_quotes()
                await self.bus.publish({"type": "quotes", "quotes": quotes, "timestamp": now_ms()})
                await self.bus.publish({"type": "health", "health": self.health()})
                for symbol in self.settings.watchlist:
                    book = self.service.book_for(symbol)
                    if book.ready:
                        await self._broadcast_depth(symbol, force=True)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self.last_error = f"poll loop: {exc}"
                logger.exception("poll loop error")
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.settings.poll_interval_s)
            except asyncio.TimeoutError:
                continue

    # ------------------------------------------------------------------ #
    # WebSocket streams
    # ------------------------------------------------------------------ #
    async def _stream_loop(self, symbol: str) -> None:
        import websockets  # local import keeps CLI/tests usable without it

        backoff = 1.0
        symbol = symbol.upper()
        adapters = self.service.exchange
        while not self._stop.is_set():
            try:
                url = adapters.stream_url(symbol, "4h")
                async with websockets.connect(url, ping_interval=20, ping_timeout=20, max_queue=512) as ws:
                    subscription = adapters.subscription_message(symbol, "4h")
                    if subscription:
                        await ws.send(json.dumps(subscription))
                    # Snapshot sync before applying diffs.
                    snapshot = await adapters.fetch_orderbook(
                        symbol, limit=min(1000, self.settings.orderbook.depth_limit)
                    )
                    book = self.service.book_for(symbol)
                    book.apply_snapshot(
                        snapshot["bids"],
                        snapshot["asks"],
                        last_update_id=snapshot.get("last_update_id"),
                        seq=snapshot.get("seq"),
                        event_time=snapshot.get("event_time"),
                    )
                    self.ws_connected[symbol] = True
                    backoff = 1.0
                    logger.info("WS connected for %s", symbol)
                    async for raw in ws:
                        if self._stop.is_set():
                            break
                        try:
                            payload = json.loads(raw)
                        except json.JSONDecodeError:
                            continue
                        for event in adapters.parse_ws_message(payload, symbol):
                            await self._handle_stream_event(symbol, event)
            except asyncio.CancelledError:
                raise
            except SequenceGapError as exc:
                self.last_error = f"{symbol} depth resync: {exc}"
                self.ws_connected[symbol] = False
                logger.warning("depth gap for %s, resyncing: %s", symbol, exc)
            except Exception as exc:
                self.ws_connected[symbol] = False
                self.last_error = f"{symbol} stream: {type(exc).__name__}: {exc}"
                logger.warning("WS error for %s: %s", symbol, exc)
            finally:
                self.ws_connected[symbol] = False
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=backoff)
                return
            except asyncio.TimeoutError:
                backoff = min(30.0, backoff * 2)

    async def _handle_stream_event(self, symbol: str, event: dict[str, Any]) -> None:
        kind = event.get("type")
        if kind == "error":
            logger.warning("exchange stream error for %s: %s", symbol, event.get("message"))
            return

        if kind == "candle":
            candle = event["candle"]
            series = self.service.series_for(symbol, "4h")
            changed = series.upsert(candle)
            if changed:
                await self.bus.publish(
                    {
                        "type": "candle",
                        "symbol": symbol,
                        "candle": candle.to_dict(),
                        "closed": candle.closed,
                    }
                )
            if candle.closed and changed:
                await self._schedule_analysis(symbol, "closed-candle")
            return

        if kind in ("depth_snapshot", "depth_diff"):
            book = self.service.book_for(symbol)
            if kind == "depth_snapshot":
                book.apply_snapshot(
                    event["bids"],
                    event["asks"],
                    last_update_id=event.get("last_update_id"),
                    seq=event.get("seq"),
                    event_time=event.get("event_time"),
                )
            else:
                book.apply_diff(
                    event["bids"],
                    event["asks"],
                    first_update_id=event.get("first_update_id"),
                    final_update_id=event.get("final_update_id"),
                    prev_seq=book.last_seq if event.get("prev_seq") is None else event.get("prev_seq"),
                    seq=event.get("seq"),
                    event_time=event.get("event_time"),
                )
            await self._broadcast_depth(symbol)
            return

        if kind == "trade":
            trade = Trade(
                timestamp=int(event.get("timestamp") or now_ms()),
                price=float(event.get("price", 0)),
                quantity=float(event.get("quantity", 0)),
                aggressive_side=str(event.get("side", "buy")),
            )
            self.service.flow_for(symbol).add_trade(trade)
            self.service.depth_engine.feed_trade(trade.price, trade.quantity, trade.aggressive_side)
            now = time.time()
            if now - self._last_depth_broadcast.get(f"{symbol}:flow", 0.0) > 0.5:
                self._last_depth_broadcast[f"{symbol}:flow"] = now
                await self.bus.publish(
                    {
                        "type": "orderflow",
                        "symbol": symbol,
                        "orderflow": self.service.flow_for(symbol).snapshot().to_dict(),
                    }
                )

    async def _schedule_analysis(self, symbol: str, reason: str) -> None:
        if symbol in self._analysis_pending:
            return
        self._analysis_pending.add(symbol)

        async def run() -> None:
            try:
                await asyncio.sleep(0.5)  # let the closing bar settle
                await self.analyze(symbol, reason=reason)
            finally:
                self._analysis_pending.discard(symbol)

        asyncio.create_task(run(), name=f"analysis-{symbol}")

    async def _broadcast_depth(self, symbol: str, *, force: bool = False) -> None:
        now = time.time()
        if not force and now - self._last_depth_broadcast.get(symbol, 0.0) < 0.25:
            return
        self._last_depth_broadcast[symbol] = now
        book = self.service.book_for(symbol)
        if not book.ready:
            return
        payload = self.service.depth_engine.payload(
            book, depth=min(50, self.settings.orderbook.levels)
        )
        # Skip identical payloads to avoid useless traffic.
        fingerprint = json.dumps(
            {
                "bid": payload["book"]["best_bid"],
                "ask": payload["book"]["best_ask"],
                "bids": payload["bids"][:5],
                "asks": payload["asks"][:5],
            },
            sort_keys=True,
        )
        if fingerprint == self._last_depth_payload.get(symbol):
            return
        self._last_depth_payload[symbol] = fingerprint
        await self.bus.publish(
            {
                "type": "orderbook",
                "symbol": symbol,
                "orderbook": payload,
                "timestamp": payload["metrics"]["timestamp"],
            }
        )

    # ------------------------------------------------------------------ #
    # Health
    # ------------------------------------------------------------------ #
    def health(self) -> dict[str, Any]:
        uptime = (now_ms() - self.started_at) / 1000 if self.started_at else 0
        return {
            "status": "ok" if not self.last_error else "degraded",
            "uptime_s": round(uptime, 1),
            "exchange": self.settings.exchange,
            "symbol": self.settings.symbol,
            "watchlist": self.settings.watchlist,
            "ws_enabled": self.settings.ws_enabled,
            "ws_connected": dict(self.ws_connected),
            "analyses": self.analysis_count,
            "subscribers": self.bus.subscriber_count,
            "last_error": self.last_error,
            "database": self.db.stats(),
            "server_time": now_ms(),
            "execution_enabled": self.settings.auto_execution,
        }
