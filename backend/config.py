"""Environment-driven configuration.

All secrets are read from the process environment (or a local ``.env`` file
loaded by the operator) and are never exposed through the API. The frontend
receives only :meth:`Settings.public_dict`.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

from .core.errors import ConfigurationError
from .core.timeframes import normalize_timeframe, parse_timeframe_list
from .core.utils import jsonable

ENV_PREFIX = "LIQUIDITY_"


def _read_env_file(path: Path) -> dict[str, str]:
    """Parse a minimal ``KEY=VALUE`` env file without external dependencies."""

    if not path.is_file():
        return {}
    values: dict[str, str] = {}
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip().strip('"').strip("'")
        values[key.strip()] = value
    return values


def _env_float(env: dict[str, str], key: str, default: float) -> float:
    raw = env.get(ENV_PREFIX + key)
    if raw is None or raw == "":
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ConfigurationError(f"{ENV_PREFIX}{key} must be a number, got {raw!r}") from exc


def _env_int(env: dict[str, str], key: str, default: int) -> int:
    raw = env.get(ENV_PREFIX + key)
    if raw is None or raw == "":
        return default
    try:
        return int(float(raw))
    except ValueError as exc:
        raise ConfigurationError(f"{ENV_PREFIX}{key} must be an integer, got {raw!r}") from exc


def _env_bool(env: dict[str, str], key: str, default: bool) -> bool:
    raw = env.get(ENV_PREFIX + key)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_str(env: dict[str, str], key: str, default: str) -> str:
    raw = env.get(ENV_PREFIX + key)
    return default if raw is None or raw == "" else raw.strip()


@dataclass(slots=True)
class RiskConfig:
    """Hard risk controls. Defaults are deliberately conservative."""

    account_equity: float = 10_000.0
    risk_per_trade_pct: float = 0.005
    max_risk_per_trade_pct: float = 0.01
    min_risk_reward: float = 2.0
    max_concurrent_positions: int = 1
    daily_loss_limit_pct: float = 0.02
    weekly_loss_limit_pct: float = 0.06
    max_spread_bps: float = 20.0
    taker_fee_pct: float = 0.0004
    maker_fee_pct: float = 0.0002
    slippage_bps: float = 3.0
    leverage: float = 1.0
    max_position_notional_pct: float = 1.0
    max_daily_trades: int = 6

    def validate(self) -> None:
        if not (0 < self.risk_per_trade_pct <= self.max_risk_per_trade_pct <= 1):
            raise ConfigurationError("risk percentages must satisfy 0 < per-trade <= max <= 1")
        if self.min_risk_reward < 1:
            raise ConfigurationError("min_risk_reward must be at least 1")
        if self.leverage < 1:
            raise ConfigurationError("leverage must be >= 1")


@dataclass(slots=True)
class OrderBookConfig:
    """Depth-analysis tuning knobs."""

    levels: int = 50                # levels retained per side
    window_levels: int = 20         # depth window used for imbalance
    window_pct: float = 1.0         # alternative notional window around mid (percent)
    wall_multiplier: float = 4.0    # wall = multiplier x median level size
    wall_min_notional: float = 25_000.0
    persistence_snapshots: int = 3  # snapshots required for a "persistent" wall
    stale_ms: int = 5_000
    spoof_window_ms: int = 4_000
    spoof_max_fill_ratio: float = 0.05
    max_spread_bps: float = 20.0
    depth_limit: int = 1000

    def validate(self) -> None:
        if self.levels < 1 or self.window_levels < 1:
            raise ConfigurationError("order-book levels must be positive")
        if self.wall_multiplier <= 1:
            raise ConfigurationError("wall_multiplier should be greater than 1")


@dataclass(slots=True)
class ScoringWeights:
    """Default weights of the transparent decision score (sum = 100)."""

    htf_structure: float = 22.0
    order_block: float = 14.0
    liquidity_sweep: float = 12.0
    cvd: float = 10.0
    orderbook_imbalance: float = 10.0
    fvg: float = 8.0
    candlestick: float = 6.0
    risk_reward: float = 6.0
    volume: float = 4.0
    volatility: float = 4.0
    liquidity_wall: float = 4.0

    def as_dict(self) -> dict[str, float]:
        return {f.name: float(getattr(self, f.name)) for f in fields(self)}

    def validate(self) -> None:
        for name, weight in self.as_dict().items():
            if weight < 0:
                raise ConfigurationError(f"scoring weight {name} cannot be negative")


@dataclass(slots=True)
class ScoringConfig:
    weights: ScoringWeights = field(default_factory=ScoringWeights)
    min_score: float = 65.0
    min_coverage: float = 0.55
    min_confirmations: int = 2
    require_htf_alignment: bool = True
    min_rr: float = 2.0
    require_orderbook_for_entry: bool = False
    max_countertrend_score: float = 55.0

    def validate(self) -> None:
        self.weights.validate()
        if not 0 <= self.min_score <= 100:
            raise ConfigurationError("min_score must be within 0..100")


@dataclass(slots=True)
class TimeframeConfig:
    enabled: list[str] = field(default_factory=lambda: ["4h", "1h", "15m", "5m", "1d"])
    primary: str = "4h"

    def validate(self) -> None:
        self.primary = normalize_timeframe(self.primary)
        if self.primary != "4h":
            raise ConfigurationError("the primary decision timeframe is fixed at 4H")
        self.enabled = parse_timeframe_list(self.enabled)
        if self.primary not in self.enabled:
            self.enabled.insert(0, self.primary)

    def active(self, timeframe: str) -> bool:
        return normalize_timeframe(timeframe) in self.enabled


@dataclass(slots=True)
class ExchangeConfig:
    binance_rest: str = "https://api.binance.com"
    binance_ws: str = "wss://stream.binance.com:9443/stream"
    bybit_rest: str = "https://api.bybit.com"
    bybit_ws: str = "wss://stream.bybit.com/v5/public/spot"
    okx_rest: str = "https://www.okx.com"
    okx_ws: str = "wss://ws.okx.com:8443/ws/v5/public"
    request_timeout_s: float = 15.0
    max_retries: int = 3
    backoff_base_s: float = 0.5
    read_only: bool = True
    binance_api_key: str = field(default="", repr=False)
    binance_api_secret: str = field(default="", repr=False)
    bybit_api_key: str = field(default="", repr=False)
    bybit_api_secret: str = field(default="", repr=False)
    okx_api_key: str = field(default="", repr=False)
    okx_api_secret: str = field(default="", repr=False)
    okx_passphrase: str = field(default="", repr=False)

    def credentials(self, exchange: str) -> tuple[str, str]:
        name = exchange.lower()
        if name == "binance":
            return self.binance_api_key, self.binance_api_secret
        if name == "bybit":
            return self.bybit_api_key, self.bybit_api_secret
        if name == "okx":
            return self.okx_api_key, self.okx_api_secret
        raise ConfigurationError(f"unknown exchange {exchange!r}")


@dataclass(slots=True)
class AlertConfig:
    enabled: bool = True
    telegram_enabled: bool = False
    telegram_bot_token: str = field(default="", repr=False)
    telegram_chat_id: str = field(default="", repr=False)
    webhook_enabled: bool = False
    webhook_url: str = field(default="", repr=False)
    min_severity: str = "info"
    cooldown_seconds: int = 120


@dataclass(slots=True)
class Settings:
    """Top-level application settings."""

    app_name: str = "Liquidity Intelligence AI"
    environment: str = "development"
    host: str = "0.0.0.0"
    port: int = 8000
    log_level: str = "INFO"
    log_json: bool = True

    exchange: str = "binance"
    symbol: str = "BTCUSDT"
    watchlist: list[str] = field(default_factory=lambda: ["BTCUSDT", "ETHUSDT", "SOLUSDT"])
    candle_limit: int = 500
    max_candles: int = 2_000
    auto_execution: bool = False  # execution is opt-in and off by default
    poll_interval_s: float = 15.0
    ws_enabled: bool = True

    risk: RiskConfig = field(default_factory=RiskConfig)
    orderbook: OrderBookConfig = field(default_factory=OrderBookConfig)
    scoring: ScoringConfig = field(default_factory=ScoringConfig)
    timeframes: TimeframeConfig = field(default_factory=TimeframeConfig)
    exchanges: ExchangeConfig = field(default_factory=ExchangeConfig)
    alerts: AlertConfig = field(default_factory=AlertConfig)

    database_path: str = "data/liquidity.db"
    demo_mode: bool = False
    cors_origins: list[str] = field(default_factory=lambda: ["*"])

    # ------------------------------------------------------------------ #
    # Loading
    # ------------------------------------------------------------------ #
    @classmethod
    def load(cls, env_file: str | Path | None = None) -> "Settings":
        """Build settings from a ``.env`` file and the real environment.

        Real environment variables always win over the file so container
        orchestration can override a baked-in default.
        """

        file_values: dict[str, str] = {}
        candidate = Path(env_file) if env_file else Path.cwd() / ".env"
        if candidate.is_file():
            file_values = _read_env_file(candidate)
        env: dict[str, str] = {**file_values, **os.environ}

        settings = cls()
        settings.environment = _env_str(env, "ENV", settings.environment)
        settings.host = _env_str(env, "HOST", settings.host)
        settings.port = _env_int(env, "PORT", settings.port)
        settings.log_level = _env_str(env, "LOG_LEVEL", settings.log_level).upper()
        settings.log_json = _env_bool(env, "LOG_JSON", settings.log_json)
        settings.exchange = _env_str(env, "EXCHANGE", settings.exchange).lower()
        settings.symbol = _env_str(env, "SYMBOL", settings.symbol).upper()
        watchlist = _env_str(env, "WATCHLIST", ",".join(settings.watchlist))
        settings.watchlist = [s.strip().upper() for s in watchlist.split(",") if s.strip()]
        settings.candle_limit = _env_int(env, "CANDLE_LIMIT", settings.candle_limit)
        settings.max_candles = _env_int(env, "MAX_CANDLES", settings.max_candles)
        settings.auto_execution = _env_bool(env, "AUTO_EXECUTION", False)
        settings.poll_interval_s = _env_float(env, "POLL_INTERVAL_S", settings.poll_interval_s)
        settings.ws_enabled = _env_bool(env, "WS_ENABLED", settings.ws_enabled)
        settings.database_path = _env_str(env, "DATABASE_PATH", settings.database_path)
        settings.demo_mode = _env_bool(env, "DEMO_MODE", settings.demo_mode)
        cors = _env_str(env, "CORS_ORIGINS", ",".join(settings.cors_origins))
        settings.cors_origins = [origin.strip() for origin in cors.split(",") if origin.strip()] or ["*"]

        settings.timeframes.enabled = parse_timeframe_list(
            _env_str(env, "TIMEFRAMES", ",".join(settings.timeframes.enabled))
        )

        risk = settings.risk
        risk.account_equity = _env_float(env, "ACCOUNT_EQUITY", risk.account_equity)
        risk.risk_per_trade_pct = _env_float(env, "RISK_PER_TRADE", risk.risk_per_trade_pct)
        risk.max_risk_per_trade_pct = _env_float(env, "MAX_RISK_PER_TRADE", risk.max_risk_per_trade_pct)
        risk.min_risk_reward = _env_float(env, "MIN_RISK_REWARD", risk.min_risk_reward)
        risk.max_concurrent_positions = _env_int(env, "MAX_CONCURRENT_POSITIONS", risk.max_concurrent_positions)
        risk.daily_loss_limit_pct = _env_float(env, "DAILY_LOSS_LIMIT", risk.daily_loss_limit_pct)
        risk.weekly_loss_limit_pct = _env_float(env, "WEEKLY_LOSS_LIMIT", risk.weekly_loss_limit_pct)
        risk.max_spread_bps = _env_float(env, "MAX_SPREAD", risk.max_spread_bps)
        risk.taker_fee_pct = _env_float(env, "TAKER_FEE", risk.taker_fee_pct)
        risk.maker_fee_pct = _env_float(env, "MAKER_FEE", risk.maker_fee_pct)
        risk.slippage_bps = _env_float(env, "SLIPPAGE_BPS", risk.slippage_bps)
        risk.leverage = _env_float(env, "LEVERAGE", risk.leverage)
        risk.max_position_notional_pct = _env_float(env, "MAX_POSITION_PCT", risk.max_position_notional_pct)
        risk.max_daily_trades = _env_int(env, "MAX_DAILY_TRADES", risk.max_daily_trades)

        ob = settings.orderbook
        ob.levels = _env_int(env, "OB_LEVELS", ob.levels)
        ob.window_levels = _env_int(env, "OB_WINDOW_LEVELS", ob.window_levels)
        ob.window_pct = _env_float(env, "OB_WINDOW_PCT", ob.window_pct)
        ob.wall_multiplier = _env_float(env, "OB_WALL_MULTIPLIER", ob.wall_multiplier)
        ob.wall_min_notional = _env_float(env, "OB_WALL_MIN_NOTIONAL", ob.wall_min_notional)
        ob.persistence_snapshots = _env_int(env, "OB_WALL_PERSISTENCE", ob.persistence_snapshots)
        ob.stale_ms = _env_int(env, "OB_STALE_MS", ob.stale_ms)
        ob.depth_limit = _env_int(env, "OB_DEPTH_LIMIT", ob.depth_limit)

        scoring = settings.scoring
        scoring.min_score = _env_float(env, "MIN_SCORE", scoring.min_score)
        scoring.min_coverage = _env_float(env, "MIN_COVERAGE", scoring.min_coverage)
        scoring.min_confirmations = _env_int(env, "MIN_CONFIRMATIONS", scoring.min_confirmations)
        scoring.require_htf_alignment = _env_bool(env, "REQUIRE_HTF_ALIGNMENT", scoring.require_htf_alignment)
        scoring.min_rr = _env_float(env, "MIN_RR", scoring.min_rr)
        scoring.require_orderbook_for_entry = _env_bool(
            env, "REQUIRE_ORDERBOOK", scoring.require_orderbook_for_entry
        )
        for weight_field in fields(ScoringWeights):
            key = "WEIGHT_" + weight_field.name.upper()
            setattr(
                scoring.weights,
                weight_field.name,
                _env_float(env, key, float(getattr(scoring.weights, weight_field.name))),
            )

        ex = settings.exchanges
        ex.binance_rest = _env_str(env, "BINANCE_REST", ex.binance_rest)
        ex.bybit_rest = _env_str(env, "BYBIT_REST", ex.bybit_rest)
        ex.okx_rest = _env_str(env, "OKX_REST", ex.okx_rest)
        ex.request_timeout_s = _env_float(env, "REQUEST_TIMEOUT", ex.request_timeout_s)
        ex.max_retries = _env_int(env, "MAX_RETRIES", ex.max_retries)
        ex.read_only = _env_bool(env, "READ_ONLY", ex.read_only)
        ex.binance_api_key = env.get("BINANCE_API_KEY", "")
        ex.binance_api_secret = env.get("BINANCE_API_SECRET", "")
        ex.bybit_api_key = env.get("BYBIT_API_KEY", "")
        ex.bybit_api_secret = env.get("BYBIT_API_SECRET", "")
        ex.okx_api_key = env.get("OKX_API_KEY", "")
        ex.okx_api_secret = env.get("OKX_API_SECRET", "")
        ex.okx_passphrase = env.get("OKX_PASSPHRASE", "")

        alerts = settings.alerts
        alerts.enabled = _env_bool(env, "ALERTS_ENABLED", alerts.enabled)
        alerts.telegram_enabled = _env_bool(env, "TELEGRAM_ENABLED", alerts.telegram_enabled)
        alerts.telegram_bot_token = env.get("TELEGRAM_BOT_TOKEN", "")
        alerts.telegram_chat_id = env.get("TELEGRAM_CHAT_ID", "")
        alerts.webhook_enabled = _env_bool(env, "WEBHOOK_ENABLED", alerts.webhook_enabled)
        alerts.webhook_url = env.get("ALERT_WEBHOOK_URL", "")
        alerts.min_severity = _env_str(env, "ALERT_MIN_SEVERITY", alerts.min_severity)
        alerts.cooldown_seconds = _env_int(env, "ALERT_COOLDOWN", alerts.cooldown_seconds)

        settings.validate()
        return settings

    # ------------------------------------------------------------------ #
    # Validation / serialisation
    # ------------------------------------------------------------------ #
    def validate(self) -> None:
        if self.exchange not in {"binance", "bybit", "okx"}:
            raise ConfigurationError(f"unsupported exchange {self.exchange!r}")
        if self.candle_limit < 50:
            raise ConfigurationError("candle_limit must be at least 50 for structural analysis")
        if self.max_candles < self.candle_limit:
            raise ConfigurationError("max_candles must be >= candle_limit")
        self.risk.validate()
        self.orderbook.validate()
        self.scoring.validate()
        self.timeframes.validate()
        if not self.symbol:
            raise ConfigurationError("symbol is required")
        if self.auto_execution:
            # Execution is intentionally opt-in and requires an explicit flag.
            if self.exchanges.read_only:
                raise ConfigurationError(
                    "AUTO_EXECUTION requires LIQUIDITY_READ_ONLY=false and a dedicated execution adapter"
                )

    def public_dict(self) -> dict[str, Any]:
        """Configuration safe to send to the browser (no secrets)."""

        def scrub(value: Any) -> Any:
            if isinstance(value, dict):
                return {
                    k: (
                        "***"
                        if any(
                            t in k.lower()
                            for t in (
                                "secret",
                                "token",
                                "passphrase",
                                "webhook",
                                "api_key",
                                "apikey",
                                "private_key",
                                "credential",
                            )
                        )
                        else scrub(v)
                    )
                    for k, v in value.items()
                }
            return value

        data = jsonable(self)
        return scrub(data)
