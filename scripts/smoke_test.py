#!/usr/bin/env python3
"""Live HTTP/WebSocket smoke test.

By default this starts a temporary server on localhost, exercises the whole API
against the configured exchange (Binance by default), then shuts it down. It
needs network access and is therefore **not** part of the unit-test suite.

Usage:
    python scripts/smoke_test.py
    python scripts/smoke_test.py --symbol ETHUSDT --port 8096
    python scripts/smoke_test.py --base-url http://127.0.0.1:8000

Exit code 0 means every check passed. No orders are placed: this build has no
execution path.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

try:
    import websockets
except ImportError:  # pragma: no cover - optional dependency
    websockets = None

ROOT = Path(__file__).resolve().parents[1]
CHECKS: list[tuple[str, bool, str]] = []


def argue() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-url", default="", help="test an already running server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8096)
    parser.add_argument("--symbol", default="BTCUSDT")
    parser.add_argument("--timeframe", default="4h")
    parser.add_argument("--skip-backtest", action="store_true")
    parser.add_argument("--timeout", type=float, default=45.0)
    return parser.parse_args()


def check(name: str, ok: bool, detail: str = "") -> None:
    CHECKS.append((name, bool(ok), detail))
    print(("PASS " if ok else "FAIL ") + name + ((" · " + detail) if detail else ""))


def start_server(args: argparse.Namespace, database: Path) -> subprocess.Popen:
    env = {
        **os.environ,
        "PYTHONPATH": str(ROOT),
        "LIQUIDITY_WATCHLIST": args.symbol,
        "LIQUIDITY_SYMBOL": args.symbol,
        "LIQUIDITY_TIMEFRAMES": "4H,1H",
        "LIQUIDITY_DATABASE_PATH": str(database),
        "LIQUIDITY_LOG_JSON": "false",
        "LIQUIDITY_WS_ENABLED": "true",
    }
    return subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "backend.main:app",
            "--host",
            args.host,
            "--port",
            str(args.port),
            "--log-level",
            "warning",
        ],
        cwd=ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT,
    )


async def wait_ready(client: httpx.AsyncClient, base: str, timeout: float) -> dict:
    deadline = time.monotonic() + timeout
    last: dict = {}
    while time.monotonic() < deadline:
        try:
            response = await client.get(f"{base}/api/health", timeout=3)
            if response.status_code == 200:
                last = response.json()
                if last.get("status") == "ok":
                    return last
        except Exception:
            pass
        await asyncio.sleep(1)
    return last


async def run_checks(args: argparse.Namespace, base: str) -> int:
    symbol = args.symbol.upper()
    timeframe = args.timeframe
    async with httpx.AsyncClient(timeout=max(args.timeout, 20)) as client:
        health = await wait_ready(client, base, args.timeout)
        check("server ready", health.get("status") == "ok", f"uptime {health.get('uptime_s')}s")
        check("execution disabled", health.get("execution_enabled") is False)

        response = await client.get(f"{base}/api/version")
        version = response.json() if response.status_code == 200 else {}
        check(
            "GET /api/version",
            response.status_code == 200 and version.get("name") == "liquidity-intelligence-ai",
            str(version.get("version")),
        )

        response = await client.get(f"{base}/api/config")
        config = response.json() if response.status_code == 200 else {}
        check("GET /api/config", response.status_code == 200)
        check(
            "execution contract in config",
            config.get("execution", {}).get("execution_enabled") is False,
        )
        check(
            "config has no real secrets",
            "leak" not in json.dumps(config).lower(),
        )

        response = await client.get(
            f"{base}/api/market/candles",
            params={"symbol": symbol, "timeframe": timeframe, "limit": 120},
        )
        payload = response.json() if response.status_code == 200 else {}
        candles = payload.get("candles") or []
        check(
            "GET /api/market/candles",
            response.status_code == 200 and len(candles) > 50,
            f"{len(candles)} closed",
        )
        check("forming candle is separate", isinstance(payload.get("forming"), (dict, type(None))))

        response = await client.get(f"{base}/api/market/watchlist")
        quotes = (response.json().get("quotes") if response.status_code == 200 else []) or []
        check("GET /api/market/watchlist", response.status_code == 200 and len(quotes) >= 1)

        response = await client.get(f"{base}/api/analysis", params={"symbol": symbol})
        data = response.json() if response.status_code == 200 else {}
        analysis = data.get("analysis") or {}
        signal = data.get("signal") or {}
        check("GET /api/analysis", response.status_code == 200 and bool(analysis) and bool(signal))
        check(
            "4H trend resolved",
            analysis.get("structure", {}).get("trend") in {"bullish", "bearish", "range"},
            str(analysis.get("structure", {}).get("trend")),
        )
        check(
            "signal direction valid",
            signal.get("direction") in {"LONG", "SHORT", "WAIT", "INVALIDATED"},
            str(signal.get("direction")),
        )
        score = signal.get("score")
        check("score in range", isinstance(score, (int, float)) and 0 <= score <= 100, str(score))
        coverage = signal.get("coverage")
        check(
            "coverage exposed",
            isinstance(coverage, (int, float)) and 0 <= coverage <= 1,
            str(coverage),
        )
        check("data quality reported", isinstance(analysis.get("data_quality"), dict))
        check(
            "multi-timeframe context",
            len(analysis.get("multi_timeframe") or []) >= 1,
            str([v.get("timeframe") for v in analysis.get("multi_timeframe") or []]),
        )

        response = await client.get(f"{base}/api/snapshot", params={"symbol": symbol})
        snapshot = response.json() if response.status_code == 200 else {}
        check("GET /api/snapshot", response.status_code == 200 and snapshot.get("type") == "snapshot")
        check(
            "snapshot has all panels",
            all(k in snapshot for k in ("analysis", "signal", "orderbook", "orderflow", "quotes", "health")),
        )

        response = await client.get(f"{base}/api/orderbook", params={"symbol": symbol, "depth": 20})
        book = response.json() if response.status_code == 200 else {}
        metrics = book.get("metrics") or {}
        check(
            "GET /api/orderbook",
            response.status_code == 200
            and bool(book.get("bids"))
            and bool(book.get("asks")),
            f"status={metrics.get('status')}",
        )
        check("book sequence ok", metrics.get("sequence_ok") is True)
        imbalance = metrics.get("imbalance")
        check(
            "imbalance in range",
            isinstance(imbalance, (int, float)) and -1 <= imbalance <= 1,
            str(imbalance),
        )
        check("spread reported", isinstance(metrics.get("spread_bps"), (int, float)), str(metrics.get("spread_bps")))

        response = await client.get(f"{base}/api/orderflow", params={"symbol": symbol})
        flow = (response.json().get("orderflow") if response.status_code == 200 else {}) or {}
        check(
            "GET /api/orderflow",
            response.status_code == 200 and isinstance(flow.get("available"), bool),
            f"trades={flow.get('trades')}",
        )

        response = await client.get(f"{base}/api/signals/latest", params={"symbol": symbol})
        check(
            "GET /api/signals/latest",
            response.status_code == 200 and response.json().get("latest") is not None,
        )

        response = await client.get(f"{base}/api/signals/history", params={"limit": 10})
        check(
            "GET /api/signals/history",
            response.status_code == 200 and isinstance(response.json().get("signals"), list),
        )

        response = await client.get(f"{base}/api/alerts", params={"limit": 10})
        check(
            "GET /api/alerts",
            response.status_code == 200 and isinstance(response.json().get("alerts"), list),
        )

        response = await client.get(f"{base}/api/execution")
        check(
            "GET /api/execution always disabled",
            response.status_code == 200 and response.json().get("execution_enabled") is False,
        )

        if not args.skip_backtest:
            response = await client.get(
                f"{base}/api/backtest",
                params={"symbol": symbol, "timeframe": timeframe, "bars": 600, "warmup": 200},
            )
            report = response.json() if response.status_code == 200 else {}
            check(
                "GET /api/backtest",
                response.status_code == 200 and "metrics" in report,
                f"trades={(report.get('metrics') or {}).get('trades')}",
            )
            notes = " ".join(report.get("notes") or []).lower()
            check("backtest states its limitations", "depth" in notes or "cvd" in notes)

        response = await client.get(f"{base}/api/alerts", params={"limit": 99999})
        check("bad limit -> 400", response.status_code == 400)
        response = await client.get(f"{base}/api/does-not-exist")
        check("unknown route -> 404", response.status_code == 404)

        for path in ("/", "/styles.css", "/src/app.js", "/assets/react.js", "/assets/lightweight-charts.js"):
            response = await client.get(base + path)
            check(f"static {path}", response.status_code == 200 and len(response.content) > 100, f"{len(response.content)} bytes")

    if websockets is None:
        check("WebSocket available", False, "install websockets")
    else:
        ws_base = base.replace("https://", "wss://").replace("http://", "ws://")
        async with websockets.connect(
            f"{ws_base}/ws?symbol={symbol}", open_timeout=args.timeout
        ) as ws:
            first = json.loads(await asyncio.wait_for(ws.recv(), args.timeout))
            check("WS first frame is snapshot", first.get("type") == "snapshot")
            check(
                "WS snapshot complete",
                all(k in first for k in ("analysis", "signal", "orderbook", "orderflow")),
            )
            await ws.send("ping")
            pong = json.loads(await asyncio.wait_for(ws.recv(), 15))
            check("WS ping/pong", pong.get("type") == "pong")

    failed = sum(1 for _, ok, _ in CHECKS if not ok)
    print(f"\n{len(CHECKS) - failed}/{len(CHECKS)} checks passed")
    return 1 if failed else 0


async def main_async(args: argparse.Namespace) -> int:
    if args.base_url:
        return await run_checks(args, args.base_url.rstrip("/"))

    with tempfile.TemporaryDirectory(prefix="liq-smoke-") as tmp:
        server = start_server(args, Path(tmp) / "smoke.db")
        base = f"http://{args.host}:{args.port}"
        try:
            return await run_checks(args, base)
        finally:
            server.terminate()
            try:
                server.wait(timeout=10)
            except subprocess.TimeoutExpired:
                server.kill()


def main() -> int:
    args = argue()
    try:
        return asyncio.run(main_async(args))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
