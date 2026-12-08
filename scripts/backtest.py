#!/usr/bin/env python3
"""CLI backtest for the 4H SMC strategy.

Example:
    python scripts/backtest.py --symbol BTCUSDT --bars 2000 --warmup 220
    python scripts/backtest.py --symbol ETHUSDT --json > eth.json

The report is hypothetical: fees and slippage are modelled, historical depth and
CVD are not available, and a single symbol sample proves nothing.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.backtesting.service import run_backtest_request  # noqa: E402
from backend.config import Settings  # noqa: E402
from backend.exchanges.base import build_exchange  # noqa: E402


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Backtest the 4H SMC strategy")
    parser.add_argument("--symbol", default="BTCUSDT")
    parser.add_argument("--timeframe", default="4h", help="decision timeframe (4h recommended)")
    parser.add_argument("--bars", type=int, default=2000)
    parser.add_argument("--warmup", type=int, default=220)
    parser.add_argument("--json", action="store_true", help="print the raw JSON report")
    parser.add_argument("--equity", type=float, default=None, help="override account equity")
    return parser.parse_args()


async def run(args: argparse.Namespace) -> int:
    settings = Settings.load()
    if args.equity:
        settings.risk.account_equity = args.equity
    exchange = build_exchange(settings)
    try:
        report = await run_backtest_request(
            settings,
            exchange,
            symbol=args.symbol,
            timeframe=args.timeframe,
            bars=max(args.bars, args.warmup + 50),
            warmup=args.warmup,
        )
    finally:
        await exchange.close()

    if args.json:
        print(json.dumps(report, indent=2))
        return 0

    metrics = report["metrics"]
    counts = report["counts"]
    print(
        f"\n{report['symbol']} {report['timeframe']} · {report['bars']} bars · "
        f"{report['loaded_candles']} loaded"
    )
    print(f"signals {counts['signals_generated']} · filled {counts['orders_filled']} · "
          f"expired {counts['orders_expired']} · cancelled {counts['orders_cancelled']}")
    print(f"trades {metrics['trades']} · win rate {metrics['win_rate'] * 100:.1f}% · "
          f"profit factor {metrics['profit_factor']}")
    print(f"net P&L {metrics['net_pnl']:+.2f} ({metrics['total_return'] * 100:+.2f}%) · "
          f"max DD {metrics['max_drawdown'] * 100:.2f}% · avg R {metrics['average_r']:+.2f}")
    print("\nThis is a hypothetical simulation, not a promise of future results.")
    print(report["disclaimer"])
    return 0


def main() -> int:
    args = parse_args()
    try:
        return asyncio.run(run(args))
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
