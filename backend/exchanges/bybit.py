"""Bybit v5 public market-data adapter (REST + WebSocket)."""

from __future__ import annotations

from typing import Any

from ..core.errors import ExchangeError
from ..core.types import Candle
from ..core.timeframes import timeframe_ms
from ..core.utils import now_ms
from .base import BaseExchange, sort_candles


class BybitExchange(BaseExchange):
    name = "bybit"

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
            "category": "spot",
            "symbol": self.native_symbol(symbol),
            "interval": self.interval(timeframe),
            "limit": min(1000, max(1, limit)),
        }
        if end_time is not None:
            params["end"] = int(end_time)
        response = await self._get("/v5/market/kline", params, base=self.config.bybit_rest)
        payload = response.json()
        if payload.get("retCode") != 0:
            raise ExchangeError(self.name, str(payload.get("retMsg", "kline request failed")))
        rows = payload.get("result", {}).get("list", [])
        now = now_ms()
        duration = timeframe_ms(timeframe)
        candles = []
        for row in rows:
            try:
                start = int(row[0])
                candles.append(
                    Candle(
                        open_time=start,
                        open=float(row[1]),
                        high=float(row[2]),
                        low=float(row[3]),
                        close=float(row[4]),
                        volume=float(row[5]),
                        quote_volume=float(row[6]) if len(row) > 6 else 0.0,
                        close_time=start + duration - 1,
                        closed=start + duration <= now,
                    )
                )
            except (IndexError, TypeError, ValueError) as exc:
                raise ExchangeError(self.name, f"malformed kline row: {row}") from exc
        return sort_candles(candles)

    async def fetch_orderbook(self, symbol: str, *, limit: int = 200) -> dict[str, Any]:
        response = await self._get(
            "/v5/market/orderbook",
            {"category": "spot", "symbol": self.native_symbol(symbol), "limit": min(200, max(1, limit))},
            base=self.config.bybit_rest,
        )
        payload = response.json()
        if payload.get("retCode") != 0:
            raise ExchangeError(self.name, str(payload.get("retMsg", "depth request failed")))
        result = payload.get("result", {})
        try:
            return {
                "bids": [(float(p), float(q)) for p, q in result.get("b", [])],
                "asks": [(float(p), float(q)) for p, q in result.get("a", [])],
                "last_update_id": int(result["u"]) if result.get("u") else None,
                "seq": int(result["seq"]) if result.get("seq") else None,
                "event_time": int(result.get("ts", now_ms())),
            }
        except (KeyError, TypeError, ValueError) as exc:
            raise ExchangeError(self.name, "malformed depth payload") from exc

    async def fetch_recent_trades(self, symbol: str, *, limit: int = 500) -> list[dict[str, Any]]:
        response = await self._get(
            "/v5/market/recent-trade",
            {"category": "spot", "symbol": self.native_symbol(symbol), "limit": min(500, max(1, limit))},
            base=self.config.bybit_rest,
        )
        payload = response.json()
        if payload.get("retCode") != 0:
            return []
        trades = []
        for row in payload.get("result", {}).get("list", []):
            try:
                trades.append(
                    {
                        "timestamp": int(row["time"]),
                        "price": float(row["price"]),
                        "quantity": float(row["size"]),
                        "side": "buy" if str(row["side"]).lower() == "buy" else "sell",
                    }
                )
            except (KeyError, TypeError, ValueError):
                continue
        return trades

    async def fetch_ticker(self, symbol: str) -> dict[str, Any]:
        response = await self._get(
            "/v5/market/tickers",
            {"category": "spot", "symbol": self.native_symbol(symbol)},
            base=self.config.bybit_rest,
        )
        payload = response.json()
        rows = payload.get("result", {}).get("list", [])
        if not rows:
            return {}
        row = rows[0]
        try:
            return {
                "symbol": symbol,
                "last": float(row["lastPrice"]),
                "change_pct_24h": float(row.get("price24hPcnt", 0)) * 100,
                "volume_24h": float(row.get("turnover24h", 0)),
            }
        except (KeyError, TypeError, ValueError):
            return {}

    def stream_url(self, symbol: str, timeframe: str) -> str:
        return self.config.bybit_ws

    def subscription_message(self, symbol: str, timeframe: str) -> dict[str, Any]:
        native = self.native_symbol(symbol)
        return {
            "op": "subscribe",
            "args": [
                f"kline.{self.interval(timeframe)}.{native}",
                f"orderbook.200.{native}",
                f"publicTrade.{native}",
            ],
        }

    def parse_ws_message(self, payload: dict[str, Any], symbol: str) -> list[dict[str, Any]]:
        if "op" in payload or "success" in payload:
            return []
        topic = str(payload.get("topic", ""))
        data = payload.get("data")
        if topic.startswith("kline."):
            events = []
            for row in data or []:
                try:
                    start = int(row["start"])
                    events.append(
                        {
                            "type": "candle",
                            "candle": Candle(
                                open_time=start,
                                open=float(row["open"]),
                                high=float(row["high"]),
                                low=float(row["low"]),
                                close=float(row["close"]),
                                volume=float(row["volume"]),
                                close_time=int(row.get("end", start)) ,
                                closed=bool(row.get("confirm", False)),
                            ),
                        }
                    )
                except (KeyError, TypeError, ValueError):
                    continue
            return events
        if topic.startswith("orderbook."):
            if not isinstance(data, dict):
                return []
            book_type = payload.get("type", "delta")
            bids = [(float(p), float(q)) for p, q in data.get("b", [])]
            asks = [(float(p), float(q)) for p, q in data.get("a", [])]
            seq = int(data["seq"]) if data.get("seq") else None
            update_id = int(data["u"]) if data.get("u") else None
            if book_type == "snapshot":
                return [
                    {
                        "type": "depth_snapshot",
                        "bids": bids,
                        "asks": asks,
                        "last_update_id": update_id,
                        "seq": seq,
                        "event_time": int(payload.get("ts", now_ms())),
                    }
                ]
            return [
                {
                    "type": "depth_diff",
                    "bids": bids,
                    "asks": asks,
                    "final_update_id": update_id,
                    "seq": seq,
                    "event_time": int(payload.get("ts", now_ms())),
                }
            ]
        if topic.startswith("publicTrade."):
            events = []
            for row in data or []:
                try:
                    events.append(
                        {
                            "type": "trade",
                            "price": float(row["p"]),
                            "quantity": float(row["v"]),
                            "side": "buy" if str(row.get("S", "")).lower() == "buy" else "sell",
                            "timestamp": int(row.get("T", payload.get("ts", now_ms()))),
                        }
                    )
                except (KeyError, TypeError, ValueError):
                    continue
            return events
        return []
