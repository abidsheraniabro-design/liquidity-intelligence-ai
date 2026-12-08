"""Core utilities, timeframes and configuration loading."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend.config import Settings
from backend.core.errors import ConfigurationError
from backend.core.timeframes import (
    normalize_timeframe,
    parse_timeframe_list,
    timeframe_ms,
)
from backend.core.utils import clamp, jsonable, mean, safe_div


def test_timeframe_normalisation():
    assert normalize_timeframe("4H") == "4h"
    assert normalize_timeframe("1D") == "1d"
    assert normalize_timeframe("H4") == "4h"
    assert normalize_timeframe("4hour") == "4h"
    assert normalize_timeframe("1w") == "1w"


def test_timeframe_rejects_unknown():
    with pytest.raises(ConfigurationError):
        normalize_timeframe("7h")


def test_timeframe_ms():
    assert timeframe_ms("4h") == 4 * 60 * 60 * 1000
    assert timeframe_ms("1d") == 24 * 60 * 60 * 1000


def test_parse_timeframe_list_dedupes_and_keeps_primary_first():
    parsed = parse_timeframe_list("4H,1H,15M,4h")
    assert parsed[0] == "4h"
    assert parsed.count("4h") == 1
    assert "1h" in parsed and "15m" in parsed
    # The primary timeframe is injected when missing.
    assert parse_timeframe_list("1h,15m")[0] == "4h"


def test_utils_numeric_helpers():
    assert clamp(5, 0, 1) == 1
    assert clamp(-5, 0, 1) == 0
    assert safe_div(1, 0, default=0.0) == 0.0
    assert safe_div(4, 2) == 2
    assert mean([]) == 0.0
    assert mean([1, 2, 3]) == 2.0


def test_jsonable_handles_nested_dataclasses():
    from backend.core.types import Candle

    candle = Candle(0, 1.0, 2.0, 0.5, 1.5, 10.0)
    payload = jsonable({"a": [candle], "b": (1, 2)})
    assert payload["a"][0]["close"] == 1.5
    assert payload["b"] == [1, 2]


def test_settings_loads_env_file_and_validates(tmp_path: Path):
    env_file = tmp_path / ".env"
    env_file.write_text(
        "\n".join(
            [
                "LIQUIDITY_EXCHANGE=bybit",
                "LIQUIDITY_SYMBOL=ETHUSDT",
                "LIQUIDITY_RISK_PER_TRADE=0.004",
                "LIQUIDITY_MAX_RISK_PER_TRADE=0.008",
                "LIQUIDITY_CORS_ORIGINS=http://localhost:5173,https://example.com",
                "LIQUIDITY_TIMEFRAMES=4H,1H,15M",
            ]
        ),
        encoding="utf-8",
    )
    settings = Settings.load(env_file)
    assert settings.exchange == "bybit"
    assert settings.symbol == "ETHUSDT"
    assert settings.risk.risk_per_trade_pct == pytest.approx(0.004)
    assert settings.cors_origins == ["http://localhost:5173", "https://example.com"]
    assert settings.timeframes.enabled[0] == "4h"


def test_settings_public_dict_redacts_secrets():
    settings = Settings()
    settings.exchanges.binance_api_key = "super-secret-key"
    settings.alerts.telegram_bot_token = "123:secret"
    public = settings.public_dict()
    serialised = str(public)
    assert "super-secret-key" not in serialised
    assert "123:secret" not in serialised


def test_invalid_risk_configuration_is_rejected():
    settings = Settings()
    settings.risk.risk_per_trade_pct = 0.05
    settings.risk.max_risk_per_trade_pct = 0.01
    with pytest.raises(ConfigurationError):
        settings.validate()
