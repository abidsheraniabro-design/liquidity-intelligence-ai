"""Binance public market-data adapter (REST + combined WebSocket)."""

from __future__ import annotations

from typing import Any

from ..core.errors import ExchangeError
from ..core.types import Candle
from ..core.utils import now_ms
from .base import BaseExchange, sort_candles


class BinanceExchange(BaseExchange):
    name = "binance"

    def native_symbol(self, symbol: str) -> str:
        return symbol.replace("-", "").replace("/", "").upper()

    async def fetch_candles(
        self,
        symbol: str,
        timeframe: str,
        *,
        limit: int = 500,
        end_time: int | None = None,
    ) -> list[Candle]:
        params: dict[str, Any] = {
            "symbol": self.native_symbol(symbol),
            "interval": self.interval(timeframe),
            "limit": min(1000, max(1, limit)),
        }
        if end_time is not None:
            params["endTime"] = int(end_time)
        response = await self._get("/api/v3/klines", params, base=self.config.binance_rest)
        payload = response.json()
        if not isinstance(payload, list):
            raise ExchangeError(self.name, f"unexpected kline payload: {str(payload)[:200]}")
        now = now_ms()
        candles: list[Candle] = []
        for row in payload:
            try:
                close_time = int(row[6])
                candles.append(
                    Candle(
                        open_time=int(row[0]),
                        open=float(row[1]),
                        high=float(row[2]),
                        low=float(row[3]),
                        close=float(row[4]),
                        volume=float(row[5]),
                        close_time=close_time,
                        closed=close_time <= now,
                        trades=int(row[8]) if len(row) > 8 else 0,
                        quote_volume=float(row[7]) if len(row) > 7 else 0.0,
                    )
                )
            except (IndexError, TypeError, ValueError) as exc:
                raise ExchangeError(self.name, f"malformed kline row: {row}") from exc
        return sort_candles(candles)

    async def fetch_orderbook(self, symbol: str, *, limit: int = 200) -> dict[str, Any]:
        response = await self._get(
            "/api/v3/depth",
            {"symbol": self.native_symbol(symbol), "limit": min(1000, max(5, limit))},
            base=self.config.binance_rest,
        )
        payload = response.json()
        try:
            return {
                "bids": [(float(p), float(q)) for p, q in payload["bids"]],
                "asks": [(float(p), float(q)) for p, q in payload["asks"]],
                "last_update_id": int(payload["lastUpdateId"]),
                "seq": None,
                "event_time": now_ms(),
            }
        except (KeyError, TypeError, ValueError) as exc:
            raise ExchangeError(self.name, f"malformed depth payload: {str(payload)[:200]}") from exc

    async def fetch_recent_trades(self, symbol: str, *, limit: int = 500) -> list[dict[str, Any]]:
        response = await self._get(
            "/api/v3/aggTrades",
            {"symbol": self.native_symbol(symbol), "limit": min(1000, max(1, limit))},
            base=self.config.binance_rest,
        )
        rows = response.json()
        trades = []
        for row in rows if isinstance(rows, list) else []:
            try:
                trades.append(
                    {
                        "timestamp": int(row["T"]),
                        "price": float(row["p"]),
                        "quantity": float(row["q"]),
                        "side": "sell" if row["m"] else "buy",
                    }
                )
            except (KeyError, TypeError, ValueError):
                continue
        return trades

    async def fetch_ticker(self, symbol: str) -> dict[str, Any]:
        response = await self._get(
            "/api/v3/ticker/24hr",
            {"symbol": self.native_symbol(symbol)},
            base=self.config.binance_rest,
        )
        payload = response.json()
        try:
            return {
                "symbol": symbol,
                "last": float(payload["lastPrice"]),
                "change_pct_24h": float(payload["priceChangePercent"]),
                "volume_24h": float(payload["quoteVolume"]),
            }
        except (KeyError, TypeError, ValueError):
            return {}

    def stream_url(self, symbol: str, timeframe: str) -> str:
        native = self.native_symbol(symbol).lower()
        interval = self.interval(timeframe)
        streams = [
            f"{native}@kline_{interval}",
            f"{native}@depth@100ms",
            f"{native}@aggTrade",
        ]
        return f"{self.config.binance_ws}?streams={'/'.join(streams)}"

    def parse_ws_message(self, payload: dict[str, Any], symbol: str) -> list[dict[str, Any]]:
        data = payload.get("data") if isinstance(payload, dict) and "data" in payload else payload
        if not isinstance(data, dict):
            return []
        event = data.get("e")
        if event == "kline":
            k = data.get("k", {})
            close_time = int(k.get("T", 0))
            return [
                {
                    "type": "candle",
                    "candle": Candle(
                        open_time=int(k.get("t", 0)),
                        open=float(k.get("o", 0)),
                        high=float(k.get("h", 0)),
                        low=float(k.get("l", 0)),
                        close=float(k.get("c", 0)),
                        volume=float(k.get("v", 0)),
                        close_time=close_time,
                        closed=bool(k.get("x", False)),
                        trades=int(k.get("n", 0)),
                        quote_volume=float(k.get("q", 0)),
                    ),
                }
            ]
        if event == "depthUpdate":
            return [
                {
                    "type": "depth_diff",
                    "bids": [(float(p), float(q)) for p, q in data.get("b", [])],
                    "asks": [(float(p), float(q)) for p, q in data.get("a", [])],
                    "first_update_id": int(data.get("U", 0)),
                    "final_update_id": int(data.get("u", 0)),
                    "event_time": int(data.get("E", 0)),
                }
            ]
        if event == "aggTrade":
            return [
                {
                    "type": "trade",
                    "price": float(data.get("p", 0)),
                    "quantity": float(data.get("q", 0)),
                    "side": "sell" if data.get("m") else "buy",
                    "timestamp": int(data.get("T", 0)),
                }
            ]
        if event == "error":
            return [{"type": "error", "message": str(data)}]
        return []
