"""OKX v5 public market-data adapter (optional).

OKX order books are checksum-protected. :func:`okx_checksum` is provided so a
caller that keeps the raw string levels can validate a snapshot/diff before it
is applied. The analysis engines only consume the normalised numeric levels.
"""

from __future__ import annotations

import zlib
from typing import Any, Sequence

from ..core.errors import ExchangeError
from ..core.types import Candle
from ..core.timeframes import normalize_timeframe, timeframe_ms
from ..core.utils import now_ms
from .base import BaseExchange, sort_candles

_QUOTES = ("USDT", "USDC", "USD", "BTC", "ETH", "EUR")


def okx_checksum(bids: Sequence[Sequence[str]], asks: Sequence[Sequence[str]]) -> int:
    """OKX CRC32 checksum over the top 25 levels of each side."""

    parts: list[str] = []
    for level in list(bids)[:25]:
        parts.extend([str(level[0]), str(level[1])])
    for level in list(asks)[:25]:
        parts.extend([str(level[0]), str(level[1])])
    return zlib.crc32(":".join(parts).encode("utf-8")) & 0xFFFFFFFF


class OkxExchange(BaseExchange):
    name = "okx"

    def native_symbol(self, symbol: str) -> str:
        raw = symbol.replace("-", "").replace("/", "").upper()
        for quote in _QUOTES:
            if raw.endswith(quote) and len(raw) > len(quote):
                return f"{raw[: -len(quote)]}-{quote}"
        return raw

    async def fetch_candles(
        self,
        symbol: str,
        timeframe: str,
        *,
        limit: int = 300,
        end_time: int | None = None,
    ) -> list[Candle]:
        params: dict[str, Any] = {
            "instId": self.native_symbol(symbol),
            "bar": self.interval(timeframe),
            "limit": min(300, max(1, limit)),
        }
        if end_time is not None:
            params["before"] = int(end_time)
        response = await self._get("/api/v5/market/candles", params, base=self.config.okx_rest)
        payload = response.json()
        if payload.get("code") != "0":
            raise ExchangeError(self.name, str(payload.get("msg", "kline request failed")))
        rows = payload.get("data", [])
        duration = timeframe_ms(timeframe)
        candles = []
        for row in rows:
            try:
                start = int(row[0])
                confirmed = str(row[8]) == "1" if len(row) > 8 else (start + duration <= now_ms())
                candles.append(
                    Candle(
                        open_time=start,
                        open=float(row[1]),
                        high=float(row[2]),
                        low=float(row[3]),
                        close=float(row[4]),
                        volume=float(row[5]),
                        quote_volume=float(row[7]) if len(row) > 7 else 0.0,
                        close_time=start + duration - 1,
                        closed=confirmed,
                    )
                )
            except (IndexError, TypeError, ValueError) as exc:
                raise ExchangeError(self.name, f"malformed kline row: {row}") from exc
        return sort_candles(candles)

    async def fetch_orderbook(self, symbol: str, *, limit: int = 200) -> dict[str, Any]:
        response = await self._get(
            "/api/v5/market/books",
            {"instId": self.native_symbol(symbol), "sz": min(400, max(1, limit))},
            base=self.config.okx_rest,
        )
        payload = response.json()
        if payload.get("code") != "0" or not payload.get("data"):
            raise ExchangeError(self.name, str(payload.get("msg", "depth request failed")))
        book = payload["data"][0]
        return {
            "bids": [(float(p), float(q)) for p, q, *_ in book.get("bids", [])],
            "asks": [(float(p), float(q)) for p, q, *_ in book.get("asks", [])],
            "last_update_id": None,
            "seq": int(book["seqId"]) if book.get("seqId") else None,
            "event_time": int(book.get("ts", now_ms())),
        }

    async def fetch_recent_trades(self, symbol: str, *, limit: int = 500) -> list[dict[str, Any]]:
        response = await self._get(
            "/api/v5/market/trades",
            {"instId": self.native_symbol(symbol), "limit": min(500, max(1, limit))},
            base=self.config.okx_rest,
        )
        payload = response.json()
        trades = []
        for row in payload.get("data", []) if payload.get("code") == "0" else []:
            try:
                trades.append(
                    {
                        "timestamp": int(row["ts"]),
                        "price": float(row["px"]),
                        "quantity": float(row["sz"]),
                        "side": "buy" if str(row.get("side", "")).lower() == "buy" else "sell",
                    }
                )
            except (KeyError, TypeError, ValueError):
                continue
        return trades

    async def fetch_ticker(self, symbol: str) -> dict[str, Any]:
        response = await self._get(
            "/api/v5/market/ticker",
            {"instId": self.native_symbol(symbol)},
            base=self.config.okx_rest,
        )
        payload = response.json()
        if payload.get("code") != "0" or not payload.get("data"):
            return {}
        row = payload["data"][0]
        try:
            last = float(row["last"])
            open_24h = float(row.get("open24h", last))
            change = ((last - open_24h) / open_24h * 100) if open_24h else 0.0
            return {
                "symbol": symbol,
                "last": last,
                "change_pct_24h": round(change, 3),
                "volume_24h": float(row.get("volCcy24h", 0)),
            }
        except (KeyError, TypeError, ValueError):
            return {}

    def stream_url(self, symbol: str, timeframe: str) -> str:
        return self.config.okx_ws

    @staticmethod
    def _timeframe_from_channel(channel: str) -> str:
        suffix = channel.replace("candle", "", 1)
        try:
            return normalize_timeframe(suffix.lower())
        except Exception:
            return "4h"

    def subscription_message(self, symbol: str, timeframe: str) -> dict[str, Any]:
        native = self.native_symbol(symbol)
        return {
            "op": "subscribe",
            "args": [
                {"channel": f"candle{self.interval(timeframe)}", "instId": native},
                {"channel": "books", "instId": native},
                {"channel": "trades", "instId": native},
            ],
        }

    def parse_ws_message(self, payload: dict[str, Any], symbol: str) -> list[dict[str, Any]]:
        if payload.get("event") in {"subscribe", "error", "pong"}:
            if payload.get("event") == "error":
                return [{"type": "error", "message": str(payload.get("msg", "okx ws error"))}]
            return []
        arg = payload.get("arg", {})
        channel = str(arg.get("channel", ""))
        data = payload.get("data", [])
        if channel.startswith("candle"):
            events = []
            duration = timeframe_ms(self._timeframe_from_channel(channel))
            for row in data:
                try:
                    start = int(row[0])
                    events.append(
                        {
                            "type": "candle",
                            "candle": Candle(
                                open_time=start,
                                open=float(row[1]),
                                high=float(row[2]),
                                low=float(row[3]),
                                close=float(row[4]),
                                volume=float(row[5]),
                                quote_volume=float(row[7]) if len(row) > 7 else 0.0,
                                close_time=start + duration - 1,
                                closed=str(row[8]) == "1" if len(row) > 8 else False,
                            ),
                        }
                    )
                except (IndexError, TypeError, ValueError):
                    continue
            return events
        if channel == "books":
            if not data:
                return []
            book = data[0]
            action = str(payload.get("action", "snapshot"))
            bids = [(float(p), float(q)) for p, q, *_ in book.get("bids", [])]
            asks = [(float(p), float(q)) for p, q, *_ in book.get("asks", [])]
            event = {
                "type": "depth_snapshot" if action == "snapshot" else "depth_diff",
                "bids": bids,
                "asks": asks,
                "seq": int(book["seqId"]) if book.get("seqId") else None,
                "prev_seq": int(book["prevSeqId"]) if book.get("prevSeqId") not in (None, "", "-1") else None,
                "event_time": int(book.get("ts", now_ms())),
                "checksum": book.get("checksum"),
            }
            return [event]
        if channel == "trades":
            events = []
            for row in data:
                try:
                    events.append(
                        {
                            "type": "trade",
                            "price": float(row["px"]),
                            "quantity": float(row["sz"]),
                            "side": "buy" if str(row.get("side", "")).lower() == "buy" else "sell",
                            "timestamp": int(row.get("ts", now_ms())),
                        }
                    )
                except (KeyError, TypeError, ValueError):
                    continue
            return events
        return []
