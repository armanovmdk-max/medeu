"""Central configuration.

Settings are read once from environment variables / `.env` and are immutable
at runtime (``frozen=True``). This is a deliberate safety property: no agent,
API call or strategy can modify risk limits or the trading mode while the
system is running. Changing them requires editing `.env` and restarting.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class RiskLimits(BaseSettings):
    """Hard risk limits. Upper bounds (le=...) are absolute caps that even
    the `.env` file cannot exceed."""

    model_config = SettingsConfigDict(
        env_prefix="RISK_", env_file=PROJECT_ROOT / ".env", extra="ignore", frozen=True
    )

    max_risk_per_trade_pct: float = Field(1.0, gt=0, le=2.0)
    max_daily_loss_pct: float = Field(3.0, gt=0, le=5.0)
    max_drawdown_pct: float = Field(10.0, gt=0, le=20.0)
    max_total_risk_pct: float = Field(5.0, gt=0, le=10.0)
    max_open_positions: int = Field(8, ge=1, le=20)
    max_correlated_positions: int = Field(3, ge=1, le=10)
    correlation_threshold: float = Field(0.7, gt=0, lt=1.0)
    max_position_notional_pct: float = Field(20.0, gt=0, le=50.0)
    # Sum of open position notionals vs equity (100 = no leverage).
    max_gross_exposure_pct: float = Field(100.0, gt=0, le=200.0)
    # A stop further than this from entry is treated as invalid.
    max_stop_distance_pct: float = Field(15.0, gt=0, le=30.0)
    # An approval is usable for one order within this many minutes.
    decision_ttl_min: int = Field(15, ge=1, le=60)
    # Expected round-trip costs (fees + slippage) may use at most this share of
    # the stop distance; tighter stops are uneconomic and rejected.
    max_cost_to_risk_pct: float = Field(35.0, gt=0, le=100.0)
    require_stop_loss: bool = True

    @field_validator("require_stop_loss")
    @classmethod
    def _stop_loss_mandatory(cls, v: bool) -> bool:
        if not v:
            raise ValueError("RISK_REQUIRE_STOP_LOSS cannot be disabled")
        return v


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="ASTRA_", env_file=PROJECT_ROOT / ".env", extra="ignore", frozen=True
    )

    env: Literal["development", "test", "production"] = "development"
    # Only "paper" is a valid value. Any other value fails validation at startup.
    trading_mode: Literal["paper"] = "paper"

    host: str = "127.0.0.1"
    port: int = Field(8000, ge=1, le=65535)
    database_url: str = "sqlite:///data/astra.db"
    log_dir: Path = Path("logs")
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    paper_starting_equity: float = Field(100_000.0, gt=0)
    # Seconds between checks of open paper positions against live quotes (0 = off).
    paper_monitor_interval_s: int = Field(60, ge=0, le=3600)
    # Execution Agent places risk-approved agent signals with the paper broker.
    paper_auto_execute: bool = True
    base_currency: str = "USD"

    # Provider endpoints. data-api.binance.vision is Binance's official public
    # market-data host (api.binance.com answers HTTP 451 in some regions).
    binance_base_url: str = "https://data-api.binance.vision"
    binance_ws_url: str = "wss://data-stream.binance.vision"
    alpaca_feed: Literal["iex", "sip"] = "iex"
    twelvedata_rate_per_min: int = Field(8, ge=1, le=1000)

    # Agent engine. Universe entries are provider:SYMBOL:timeframe.
    universe: str = (
        "binance:BTC/USDT:1h,binance:ETH/USDT:1h,binance:SOL/USDT:1h,binance:BNB/USDT:1h,"
        "binance:XRP/USDT:1h,binance:BTC/USDT:4h,binance:ETH/USDT:4h,kraken:BTC/USD:1h,"
        "kraken:ETH/USD:1h,twelvedata:EUR/USD:1h,twelvedata:GBP/USD:1h,twelvedata:USD/JPY:1h,"
        "twelvedata:XAU/USD:4h,alpaca:SPY:1h,alpaca:QQQ:1h,alpaca:AAPL:1h,alpaca:NVDA:1h"
    )
    macro_series: str = "FEDFUNDS,DGS10,DGS2,T10Y2Y,VIXCLS,DTWEXBGS"
    agent_refresh_data: bool = True
    agent_history_bars: int = Field(1000, ge=100, le=1000)
    agent_min_bars: int = Field(250, ge=100, le=1000)
    agent_cycle_interval_min: int = Field(0, ge=0, le=1440)  # 0 = scheduler off
    backtest_min_trades: int = Field(10, ge=1)
    backtest_min_profit_factor: float = Field(1.1, gt=0)
    backtest_max_drawdown_pct: float = Field(25.0, gt=0, le=100)
    # Signal validation uses up to this many stored bars (backfill to get more than one fetch).
    backtest_history_bars: int = Field(5000, ge=250, le=50_000)
    # Walk-forward robustness check with the signal's fixed parameters.
    backtest_wf_folds: int = Field(4, ge=2, le=20)
    backtest_wf_min_profitable_folds_pct: float = Field(50.0, ge=0, le=100)

    # Provider credentials (never returned by the API, never logged).
    twelvedata_api_key: SecretStr | None = None
    alpaca_api_key_id: SecretStr | None = None
    alpaca_api_secret_key: SecretStr | None = None
    fred_api_key: SecretStr | None = None
    ai_provider: Literal["none", "astra", "local", "openai_compatible"] = "none"
    ai_base_url: str | None = None
    ai_api_key: SecretStr | None = None
    ai_model: str | None = None

    @field_validator("trading_mode", mode="before")
    @classmethod
    def _paper_only(cls, v: object) -> object:
        if str(v).strip().lower() != "paper":
            raise ValueError(
                "ASTRA_TRADING_MODE must be 'paper'. Live trading is disabled in this build."
            )
        return "paper"

    @field_validator("twelvedata_api_key", "alpaca_api_key_id", "alpaca_api_secret_key",
                     "fred_api_key", "ai_api_key", "ai_base_url", "ai_model", mode="before")
    @classmethod
    def _empty_is_none(cls, v: object) -> object:
        return None if v in ("", None) else v

    # ----- derived values -------------------------------------------------
    def universe_items(self) -> list[tuple[str, str, str]]:
        items = []
        for raw in self.universe.split(","):
            raw = raw.strip()
            if not raw:
                continue
            parts = raw.split(":")
            if len(parts) != 3:
                raise ValueError(f"universe entry {raw!r} must be provider:SYMBOL:timeframe")
            items.append((parts[0].strip().lower(), parts[1].strip().upper(), parts[2].strip()))
        return items

    def macro_series_list(self) -> list[str]:
        return [x.strip().upper() for x in self.macro_series.split(",") if x.strip()]

    @property
    def resolved_database_url(self) -> str:
        """Make relative SQLite paths relative to the project root, so the app
        behaves the same whichever folder it is started from (Windows-safe)."""
        prefix = "sqlite:///"
        url = self.database_url
        if url.startswith(prefix) and url != "sqlite:///:memory:":
            path = Path(url[len(prefix):])
            if not path.is_absolute():
                path = PROJECT_ROOT / path
            path.parent.mkdir(parents=True, exist_ok=True)
            return prefix + path.as_posix()
        return url

    @property
    def resolved_log_dir(self) -> Path:
        d = self.log_dir if self.log_dir.is_absolute() else PROJECT_ROOT / self.log_dir
        d.mkdir(parents=True, exist_ok=True)
        return d

    def provider_credentials_status(self) -> dict[str, bool]:
        """Which providers have credentials configured — booleans only."""
        return {
            "binance": True,  # public market data, no key needed
            "kraken": True,  # public market data, no key needed
            "twelvedata": self.twelvedata_api_key is not None,
            "alpaca": self.alpaca_api_key_id is not None and self.alpaca_api_secret_key is not None,
            "fred": self.fred_api_key is not None,
        }

    def public_view(self) -> dict:
        """Configuration safe to expose to the frontend (no secrets)."""
        return {
            "env": self.env,
            "trading_mode": self.trading_mode,
            "live_trading_enabled": False,
            "host": self.host,
            "port": self.port,
            "database_backend": self.resolved_database_url.split(":", 1)[0],
            "log_level": self.log_level,
            "paper_starting_equity": self.paper_starting_equity,
            "base_currency": self.base_currency,
            "ai_provider": self.ai_provider,
            "ai_model": self.ai_model,
            "provider_credentials": self.provider_credentials_status(),
        }


@lru_cache
def get_settings() -> Settings:
    return Settings()


@lru_cache
def get_risk_limits() -> RiskLimits:
    return RiskLimits()
