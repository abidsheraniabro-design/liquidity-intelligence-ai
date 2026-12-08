"""SQLite persistence for signals, alerts and service state.

Deliberately small and dependency-free. The database is an audit log, not a
source of truth: if it is unavailable the live engine keeps running in memory and
reports the degradation through health.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import threading
from pathlib import Path
from typing import Any

from ..core.types import AlertEvent, Signal

logger = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS signals (
    id TEXT PRIMARY KEY,
    timestamp INTEGER NOT NULL,
    symbol TEXT NOT NULL,
    exchange TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    direction TEXT NOT NULL,
    score REAL NOT NULL,
    grade TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_signals_symbol_ts ON signals(symbol, timestamp DESC);

CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    timestamp INTEGER NOT NULL,
    kind TEXT NOT NULL,
    severity TEXT NOT NULL,
    symbol TEXT NOT NULL,
    message TEXT NOT NULL,
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_alerts_ts ON alerts(timestamp DESC);

CREATE TABLE IF NOT EXISTS state (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at INTEGER NOT NULL
);
"""


class Database:
    def __init__(self, path: str) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None
        self.available = False
        self.error = ""
        self._connect()

    def _connect(self) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(self.path, check_same_thread=False, timeout=10)
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.executescript(_SCHEMA)
            self._conn.commit()
            self.available = True
        except sqlite3.Error as exc:
            self.error = str(exc)
            self.available = False
            logger.warning("database unavailable (%s): %s", self.path, exc)

    # ------------------------------------------------------------------ #
    # Writes
    # ------------------------------------------------------------------ #
    def save_signal(self, signal: Signal) -> None:
        if not self.available or self._conn is None:
            return
        with self._lock:
            try:
                self._conn.execute(
                    "INSERT OR REPLACE INTO signals "
                    "(id, timestamp, symbol, exchange, timeframe, direction, score, grade, payload) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        signal.id,
                        signal.timestamp,
                        signal.symbol,
                        signal.exchange,
                        signal.timeframe,
                        signal.direction.value,
                        signal.score,
                        signal.grade,
                        json.dumps(signal.to_dict()),
                    ),
                )
                self._conn.commit()
            except sqlite3.Error as exc:
                self.error = str(exc)
                logger.warning("failed to save signal: %s", exc)

    def save_alert(self, event: AlertEvent) -> None:
        if not self.available or self._conn is None:
            return
        with self._lock:
            try:
                self._conn.execute(
                    "INSERT INTO alerts (timestamp, kind, severity, symbol, message, payload) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        event.timestamp,
                        event.kind,
                        event.severity,
                        event.symbol,
                        event.message,
                        json.dumps(event.to_dict()),
                    ),
                )
                self._conn.commit()
            except sqlite3.Error as exc:
                self.error = str(exc)
                logger.warning("failed to save alert: %s", exc)

    def set_state(self, key: str, value: dict[str, Any], *, now: int) -> None:
        if not self.available or self._conn is None:
            return
        with self._lock:
            try:
                self._conn.execute(
                    "INSERT OR REPLACE INTO state (key, value, updated_at) VALUES (?, ?, ?)",
                    (key, json.dumps(value), now),
                )
                self._conn.commit()
            except sqlite3.Error:
                pass

    # ------------------------------------------------------------------ #
    # Reads
    # ------------------------------------------------------------------ #
    def recent_signals(self, limit: int = 50, symbol: str | None = None) -> list[dict[str, Any]]:
        if not self.available or self._conn is None:
            return []
        query = "SELECT payload FROM signals"
        params: list[Any] = []
        if symbol:
            query += " WHERE symbol = ?"
            params.append(symbol.upper())
        query += " ORDER BY timestamp DESC LIMIT ?"
        params.append(limit)
        with self._lock:
            try:
                rows = self._conn.execute(query, params).fetchall()
                return [json.loads(row[0]) for row in rows]
            except sqlite3.Error:
                return []

    def recent_alerts(self, limit: int = 100) -> list[dict[str, Any]]:
        if not self.available or self._conn is None:
            return []
        with self._lock:
            try:
                rows = self._conn.execute(
                    "SELECT payload FROM alerts ORDER BY timestamp DESC LIMIT ?", (limit,)
                ).fetchall()
                return [json.loads(row[0]) for row in rows]
            except sqlite3.Error:
                return []

    def stats(self) -> dict[str, Any]:
        if not self.available or self._conn is None:
            return {"available": False, "error": self.error}
        with self._lock:
            try:
                signals = self._conn.execute("SELECT COUNT(*) FROM signals").fetchone()[0]
                alerts = self._conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0]
                last = self._conn.execute("SELECT MAX(timestamp) FROM signals").fetchone()[0]
                return {
                    "available": True,
                    "path": str(self.path),
                    "signals": signals,
                    "alerts": alerts,
                    "last_signal_time": last,
                }
            except sqlite3.Error as exc:
                return {"available": False, "error": str(exc)}

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None
            self.available = False
