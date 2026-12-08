"""SQLite audit log behaviour (degrades gracefully, never gates analysis)."""

from __future__ import annotations

from pathlib import Path

from backend.core.types import AlertEvent, Signal, SignalDirection, Trend
from backend.database.store import Database


def make_signal() -> Signal:
    return Signal(
        id="sig-db-1",
        symbol="BTCUSDT",
        exchange="binance",
        timeframe="4h",
        direction=SignalDirection.LONG,
        score=71.5,
        grade="B",
        timestamp=1_700_000_000_000,
        bias=Trend.BULLISH,
        bias_reason="test",
        setup_type="ob_retest",
        plan=None,
        explanation="test signal",
    )


def test_database_roundtrip(tmp_path: Path):
    db = Database(str(tmp_path / "nested" / "audit.db"))
    assert db.available
    signal = make_signal()
    db.save_signal(signal)
    db.save_alert(
        AlertEvent(
            kind="signal_long",
            severity="info",
            symbol="BTCUSDT",
            message="Long setup",
            timestamp=1_700_000_000_001,
        )
    )
    db.set_state("last_run", {"ok": True}, now=1_700_000_000_002)

    rows = db.recent_signals(limit=5, symbol="BTCUSDT")
    assert len(rows) == 1
    assert rows[0]["id"] == "sig-db-1"
    assert rows[0]["direction"] == "LONG"

    alerts = db.recent_alerts(limit=5)
    assert alerts[0]["kind"] == "signal_long"

    stats = db.stats()
    assert stats["available"] is True
    assert stats["signals"] == 1
    assert stats["alerts"] == 1
    db.close()
    assert not db.available


def test_database_unavailable_path_does_not_raise(tmp_path: Path):
    # A directory that cannot be created/opened as a database file.
    target = tmp_path / "folder"
    target.mkdir()
    db = Database(str(target))
    assert db.available is False
    # All operations become silent no-ops.
    db.save_signal(make_signal())
    assert db.recent_signals() == []
    assert db.recent_alerts() == []
    assert db.stats()["available"] is False
