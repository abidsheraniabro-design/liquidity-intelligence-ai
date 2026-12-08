"""Market-data orchestration: cached candles, depth snapshots, LTF context.

This service is the boundary between exchange adapters and the analysis engine.
It owns caches and freshness policy, and it degrades to explicit "unavailable"
states instead of fabricating data.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any, Sequence

from ..config import Settings
from ..core.errors import DataUnavailableError, ExchangeError, SequenceGapError
from ..core.timeframes import normalize_timeframe
from ..core.types import Candle, OrderBookMetrics, Trend
from ..core.utils import now_ms
from ..exchanges.base import BaseExchange, build_exchange
from ..orderbook.book import OrderBook
from ..orderbook.depth_engine import DepthEngine
from ..orderbook.orderflow import OrderFlowTracker, Trade
from ..smc.market_structure import analyze_market_structure
from ..strategy.context import AnalysisContext, MultiTimeframeView
from ..strategy.pipeline import build_analysis
from .candles import CandleSeries

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class Quote:
    symbol: str
    last: float
    change_pct_24h: float = 0.0
    volume_24h: float = 0.0
    timestamp: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "last": self.last,
            "change_pct_24h": self.change_pct_24h,
            "volume_24h": self.volume_24h,
            "timestamp": self.timestamp,
        }


class MarketDataService:
    """Owns per-symbol candle series, order books and order-flow trackers."""

    def __init__(self, settings: Settings, exchange: BaseExchange | None = None) -> None:
        self.settings = settings
        self.exchange = exchange or build_exchange(settings)
        self.series: dict[tuple[str, str], CandleSeries] = {}
        self.books: dict[str, OrderBook] = {}
        self.depth_engine = DepthEngine(settings.orderbook)
        self.orderflow: dict[str, OrderFlowTracker] = {}
        self._series_at: dict[tuple[str, str], float] = {}
        self._quotes: dict[str, Quote] = {}
        self._quote_at: dict[str, float] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._ltf_cache: dict[tuple[str, str], tuple[float, MultiTimeframeView]] = {}
        self._seeded: set[str] = set()

    # ------------------------------------------------------------------ #
    # Caches / series
    # ------------------------------------------------------------------ #
    def _lock(self, key: str) -> asyncio.Lock:
        if key not in self._locks:
            self._locks[key] = asyncio.Lock()
        return self._locks[key]

    def series_for(self, symbol: str, timeframe: str = "4h") -> CandleSeries:
        key = (symbol.upper(), normalize_timeframe(timeframe))
        if key not in self.series:
            self.series[key] = CandleSeries(key[0], key[1], self.settings.exchange)
        return self.series[key]

    def book_for(self, symbol: str) -> OrderBook:
        symbol = symbol.upper()
        if symbol not in self.books:
            self.books[symbol] = OrderBook(
                self.settings.exchange,
                symbol,
                depth_limit=self.settings.orderbook.depth_limit,
                stale_ms=self.settings.orderbook.stale_ms,
            )
        return self.books[symbol]

    def flow_for(self, symbol: str) -> OrderFlowTracker:
        symbol = symbol.upper()
        if symbol not in self.orderflow:
            self.orderflow[symbol] = OrderFlowTracker()
        return self.orderflow[symbol]

    # ------------------------------------------------------------------ #
    # REST refreshes
    # ------------------------------------------------------------------ #
    async def refresh_candles(
        self,
        symbol: str,
        timeframe: str = "4h",
        *,
        limit: int | None = None,
        force: bool = False,
        end_time: int | None = None,
    ) -> CandleSeries:
        symbol = symbol.upper()
        timeframe = normalize_timeframe(timeframe)
        key = (symbol, timeframe)
        series = self.series_for(symbol, timeframe)
        ttl = 10.0 if timeframe in {"1m", "5m", "15m"} else 20.0
        age = time.time() - self._series_at.get(key, 0.0)
        if not force and age < ttl and len(series) > 0:
            return series
        async with self._lock(f"{symbol}:{timeframe}:candles"):
            candles = await self.exchange.fetch_candles(
                symbol,
                timeframe,
                limit=limit or self.settings.candle_limit,
                end_time=end_time,
            )
            if not candles:
                raise DataUnavailableError(f"{symbol} {timeframe}: exchange returned no candles")
            series.replace_all(candles[-self.settings.max_candles :])
            self._series_at[key] = time.time()
            logger.debug("refreshed %s %s candles (%d)", symbol, timeframe, len(candles))
            return series

    async def refresh_orderbook(self, symbol: str, *, limit: int | None = None) -> OrderBook:
        book = self.book_for(symbol)
        snapshot = await self.exchange.fetch_orderbook(
            symbol, limit=limit or min(1000, self.settings.orderbook.depth_limit)
        )
        book.apply_snapshot(
            snapshot["bids"],
            snapshot["asks"],
            last_update_id=snapshot.get("last_update_id"),
            seq=snapshot.get("seq"),
            event_time=snapshot.get("event_time"),
        )
        return book

    async def refresh_quote(self, symbol: str, *, force: bool = False) -> Quote:
        symbol = symbol.upper()
        age = time.time() - self._quote_at.get(symbol, 0.0)
        if not force and age < 15 and symbol in self._quotes:
            return self._quotes[symbol]
        try:
            ticker = await self.exchange.fetch_ticker(symbol)
            if ticker.get("last"):
                quote = Quote(
                    symbol=symbol,
                    last=float(ticker["last"]),
                    change_pct_24h=float(ticker.get("change_pct_24h", 0.0)),
                    volume_24h=float(ticker.get("volume_24h", 0.0)),
                    timestamp=now_ms(),
                )
                self._quotes[symbol] = quote
                self._quote_at[symbol] = time.time()
                return quote
        except (ExchangeError, DataUnavailableError) as exc:
            logger.warning("ticker refresh failed for %s: %s", symbol, exc)
        if symbol in self._quotes:
            return self._quotes[symbol]
        return Quote(symbol=symbol, last=0.0, timestamp=now_ms())

    async def seed_trades(self, symbol: str) -> None:
        """Seed the order-flow tracker from recent public trades (best effort)."""

        symbol = symbol.upper()
        if symbol in self._seeded:
            return
        self._seeded.add(symbol)
        try:
            rows = await self.exchange.fetch_recent_trades(symbol, limit=500)
        except ExchangeError as exc:
            logger.info("trade seed unavailable for %s: %s", symbol, exc)
            return
        tracker = self.flow_for(symbol)
        for row in sorted(rows, key=lambda r: r["timestamp"]):
            tracker.add_trade(
                Trade(
                    timestamp=int(row["timestamp"]),
                    price=float(row["price"]),
                    quantity=float(row["quantity"]),
                    aggressive_side=str(row["side"]),
                )
            )
        logger.info("seeded %d recent trades for %s", len(rows), symbol)

    # ------------------------------------------------------------------ #
    # Multi-timeframe
    # ------------------------------------------------------------------ #
    async def _ltf_view(self, symbol: str, timeframe: str) -> MultiTimeframeView:
        key = (symbol.upper(), timeframe)
        cached = self._ltf_cache.get(key)
        if cached and time.time() - cached[0] < 60:
            return cached[1]
        try:
            series = await self.refresh_candles(symbol, timeframe, limit=200)
            structure = analyze_market_structure(series.closed, timeframe=timeframe)
            last_event = None
            if structure.last_choch is not None:
                last_event = structure.last_choch.kind
            elif structure.last_bos is not None:
                last_event = structure.last_bos.kind
            view = MultiTimeframeView(
                timeframe=timeframe,
                trend=structure.trend,
                last_event=last_event,
                position=structure.position,
                available=True,
                detail=f"{timeframe.upper()} {structure.trend.value}"
                + (f", last event {last_event}" if last_event else ""),
            )
        except (ExchangeError, DataUnavailableError) as exc:
            view = MultiTimeframeView(
                timeframe=timeframe,
                trend=Trend.RANGE,
                last_event=None,
                position="unknown",
                available=False,
                detail=f"data unavailable: {exc}",
            )
        self._ltf_cache[key] = (time.time(), view)
        return view

    async def multi_timeframe_views(self, symbol: str) -> list[MultiTimeframeView]:
        """Fetch only timeframes the user enabled; failures never block 4H."""

        tasks = [
            self._ltf_view(symbol, tf)
            for tf in self.settings.timeframes.enabled
            if tf != "4h"
        ]
        if not tasks:
            return []
        return list(await asyncio.gather(*tasks))

    # ------------------------------------------------------------------ #
    # Context / analysis
    # ------------------------------------------------------------------ #
    async def build_context(
        self,
        symbol: str,
        *,
        orderbook: OrderBookMetrics | None = None,
        include_multi_timeframe: bool = True,
    ) -> AnalysisContext:
        symbol = symbol.upper()
        series = await self.refresh_candles(symbol, "4h")
        if len(series.closed) < 50:
            raise DataUnavailableError(
                f"{symbol} 4H: only {len(series.closed)} closed candles available"
            )

        if orderbook is None:
            book = self.book_for(symbol)
            if not book.ready:
                try:
                    book = await self.refresh_orderbook(symbol)
                except ExchangeError as exc:
                    logger.warning("depth snapshot unavailable for %s: %s", symbol, exc)
            orderbook = self.depth_engine.metrics(book) if book.ready else None

        flow = self.flow_for(symbol).snapshot()
        views = await self.multi_timeframe_views(symbol) if include_multi_timeframe else []
        return build_analysis(
            symbol=symbol,
            exchange=self.settings.exchange,
            timeframe="4h",
            candles=series,
            settings=self.settings,
            orderbook=orderbook,
            orderflow=flow,
            multi_timeframe=views,
        )

    async def watchlist_quotes(self) -> list[dict[str, Any]]:
        quotes = await asyncio.gather(
            *(self.refresh_quote(symbol) for symbol in self.settings.watchlist)
        )
        return [q.to_dict() for q in quotes]

    async def close(self) -> None:
        await self.exchange.close()
