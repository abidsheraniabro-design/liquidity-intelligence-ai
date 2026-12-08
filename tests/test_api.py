"""Read-only HTTP API surface, using a stub engine (no network)."""

from __future__ import annotations

import threading

from starlette.testclient import TestClient

from backend.api.app import create_app
from backend.config import Settings
from backend.core.types import Signal, SignalDirection, Trend
from backend.execution.guard import assert_execution_allowed, execution_status
from backend.websocket.manager import EventBus


class StubSignals:
    def __init__(self) -> None:
        self._lock = threading.RLock()
        self.latest = {
            "BTCUSDT": Signal(
                id="sig-1",
                symbol="BTCUSDT",
                exchange="binance",
                timeframe="4h",
                direction=SignalDirection.WAIT,
                score=41.0,
                grade="D",
                timestamp=1_000,
                bias=Trend.RANGE,
                bias_reason="ranging",
                setup_type="none",
                plan=None,
                explanation="No trade.",
            )
        }
        self.active: dict = {}


class StubDB:
    def recent_alerts(self, limit: int = 50):
        return [{"kind": "test", "symbol": "BTCUSDT", "message": "hello"}]

    def recent_signals(self, limit: int = 50, symbol: str | None = None):
        return []

    def stats(self):
        return {"available": True, "signals": 0, "alerts": 1}


class StubEngine:
    def __init__(self) -> None:
        self.settings = Settings()
        self.settings.watchlist = ["BTCUSDT"]
        self.settings.exchanges.binance_api_key = "leak-me-if-you-can"
        self.settings.alerts.telegram_bot_token = "123:token"
        self.signals = StubSignals()
        self.db = StubDB()
        self.bus = EventBus()

    def health(self):
        return {"status": "ok", "analyses": 3}

    async def snapshot(self, symbol: str):
        return {
            "type": "snapshot",
            "symbol": symbol,
            "analysis": None,
            "signal": None,
            "orderbook": None,
            "orderflow": None,
            "signals": {},
            "quotes": [],
            "health": self.health(),
        }


def client() -> TestClient:
    engine = StubEngine()
    app = create_app(engine.settings, engine=engine, start_engine=False)
    return TestClient(app)


def test_health_and_version():
    with client() as c:
        health = c.get("/api/health").json()
        assert health["status"] == "ok"
        assert health["framework"] in {"fastapi", "starlette"}
        version = c.get("/api/version").json()
        assert version["name"] == "liquidity-intelligence-ai"


def test_config_never_exposes_secrets():
    with client() as c:
        payload = c.get("/api/config").json()
        serialised = str(payload)
        assert "leak-me-if-you-can" not in serialised
        assert "123:token" not in serialised
        assert payload["execution"]["execution_enabled"] is False
        assert "financial advice" in payload["disclaimer"].lower()


def test_signals_latest_shape():
    with client() as c:
        payload = c.get("/api/signals/latest?symbol=BTCUSDT").json()
        assert payload["latest"]["direction"] == "WAIT"
        assert payload["active"] is None


def test_alerts_and_history():
    with client() as c:
        alerts = c.get("/api/alerts?limit=5").json()
        assert alerts["alerts"][0]["kind"] == "test"
        history = c.get("/api/signals/history?limit=5").json()
        assert history == {"signals": [], "count": 0}


def test_execution_is_reported_disabled_even_when_flag_set():
    with client() as c:
        payload = c.get("/api/execution").json()
        assert payload["execution_enabled"] is False
        assert payload["auto_execution_configured"] is False


def test_execution_guard_always_refuses():
    settings = Settings()
    settings.auto_execution = True
    status = execution_status(settings)
    assert status["execution_enabled"] is False
    assert status["auto_execution_configured"] is True
    try:
        assert_execution_allowed(settings)
    except Exception as exc:  # ConfigurationError
        assert "not implemented" in str(exc)
    else:  # pragma: no cover - explicit failure
        raise AssertionError("execution must never be allowed by this build")


def test_unknown_route_is_404_and_bad_param_is_400():
    with client() as c:
        assert c.get("/api/does-not-exist").status_code == 404
        # `limit` out of range is mapped to a 400 by the handlers.
        assert c.get("/api/alerts?limit=99999").status_code == 400


def test_websocket_sends_snapshot_first_and_answers_ping():
    with client() as c:
        with c.websocket_connect("/ws?symbol=ETHUSDT") as ws:
            first = ws.receive_json()
            assert first["type"] == "snapshot"
            assert first["symbol"] == "ETHUSDT"
            ws.send_text("ping")
            assert ws.receive_json()["type"] == "pong"
