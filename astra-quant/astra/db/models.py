"""ORM models for every entity the platform stores.

Prices and quantities use Numeric to avoid float drift in stored values;
calculations convert to float/Decimal explicitly.
"""

from __future__ import annotations

import enum
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from astra.core.clock import utc_now
from astra.db.base import Base, UTCDateTime

PRICE = Numeric(28, 10)
QTY = Numeric(28, 10)


class AssetClass(str, enum.Enum):
    crypto = "crypto"
    forex = "forex"
    stock = "stock"
    etf = "etf"
    commodity = "commodity"
    macro = "macro"  # FRED series


class Side(str, enum.Enum):
    buy = "buy"
    sell = "sell"


class Direction(str, enum.Enum):
    long = "long"
    short = "short"
    flat = "flat"


class OrderStatus(str, enum.Enum):
    pending = "pending"
    rejected = "rejected"
    filled = "filled"
    cancelled = "cancelled"


class PositionStatus(str, enum.Enum):
    open = "open"
    closed = "closed"


def _enum(e: type[enum.Enum]) -> Enum:
    return Enum(e, native_enum=False, validate_strings=True, length=16)


PAPER_ONLY = "mode = 'paper'"


class Instrument(Base):
    __tablename__ = "instruments"
    __table_args__ = (UniqueConstraint("symbol", "provider", name="uq_instrument_symbol_provider"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    symbol: Mapped[str] = mapped_column(String(32), index=True)  # normalized, e.g. BTC/USDT
    provider_symbol: Mapped[str] = mapped_column(String(32))  # as the provider spells it
    provider: Mapped[str] = mapped_column(String(32))
    asset_class: Mapped[AssetClass] = mapped_column(_enum(AssetClass))
    base: Mapped[str | None] = mapped_column(String(16))
    quote: Mapped[str | None] = mapped_column(String(16))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    meta: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utc_now)


class Candle(Base):
    __tablename__ = "market_candles"
    __table_args__ = (
        UniqueConstraint("instrument_id", "timeframe", "open_time", name="uq_candle"),
        CheckConstraint("high >= low", name="ck_candle_hl"),
        CheckConstraint("volume >= 0", name="ck_candle_volume"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"), index=True)
    timeframe: Mapped[str] = mapped_column(String(8))
    open_time: Mapped[datetime] = mapped_column(UTCDateTime)
    open: Mapped[Decimal] = mapped_column(PRICE)
    high: Mapped[Decimal] = mapped_column(PRICE)
    low: Mapped[Decimal] = mapped_column(PRICE)
    close: Mapped[Decimal] = mapped_column(PRICE)
    volume: Mapped[Decimal] = mapped_column(QTY, default=0)
    source: Mapped[str] = mapped_column(String(64))  # provider + endpoint
    fetched_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utc_now)


class Quote(Base):
    __tablename__ = "quotes"
    __table_args__ = (Index("ix_quote_instr_ts", "instrument_id", "ts"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"))
    bid: Mapped[Decimal | None] = mapped_column(PRICE)
    ask: Mapped[Decimal | None] = mapped_column(PRICE)
    last: Mapped[Decimal | None] = mapped_column(PRICE)
    ts: Mapped[datetime] = mapped_column(UTCDateTime)  # exchange timestamp
    received_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utc_now)
    source: Mapped[str] = mapped_column(String(64))


class Strategy(Base):
    __tablename__ = "strategies"
    __table_args__ = (UniqueConstraint("name", "version", name="uq_strategy_version"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64))
    version: Mapped[int] = mapped_column(Integer, default=1)
    description: Mapped[str] = mapped_column(Text, default="")
    params: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    style: Mapped[str] = mapped_column(String(16), default="swing")  # intraday | swing
    active: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utc_now)


class AgentRun(Base):
    __tablename__ = "agent_runs"
    __table_args__ = (Index("ix_agent_run_agent_started", "agent_id", "started_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    agent_id: Mapped[str] = mapped_column(String(32))
    agent_name: Mapped[str] = mapped_column(String(64))
    cycle_id: Mapped[str | None] = mapped_column(String(32), index=True)
    status: Mapped[str] = mapped_column(String(16))  # ok | blocked | error
    started_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utc_now)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    inputs: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    outputs: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    validation: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    inputs_hash: Mapped[str | None] = mapped_column(String(64))
    log: Mapped[list[Any]] = mapped_column(JSON, default=list)
    error: Mapped[str | None] = mapped_column(Text)


class Signal(Base):
    __tablename__ = "signals"
    __table_args__ = (
        CheckConstraint("confidence >= 0 AND confidence <= 1", name="ck_signal_confidence"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"), index=True)
    agent_run_id: Mapped[int | None] = mapped_column(ForeignKey("agent_runs.id"))
    strategy_id: Mapped[int | None] = mapped_column(ForeignKey("strategies.id"))
    direction: Mapped[Direction] = mapped_column(_enum(Direction))
    timeframe: Mapped[str] = mapped_column(String(8))
    confidence: Mapped[float] = mapped_column(Float)
    entry: Mapped[Decimal | None] = mapped_column(PRICE)
    stop_loss: Mapped[Decimal | None] = mapped_column(PRICE)
    take_profit: Mapped[Decimal | None] = mapped_column(PRICE)
    rationale: Mapped[str] = mapped_column(Text, default="")
    inputs_hash: Mapped[str] = mapped_column(String(64))  # reproducibility fingerprint
    status: Mapped[str] = mapped_column(String(16), default="new")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utc_now)


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (
        CheckConstraint(PAPER_ONLY, name="ck_order_paper_only"),
        CheckConstraint("quantity > 0", name="ck_order_qty"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    signal_id: Mapped[int | None] = mapped_column(ForeignKey("signals.id"))
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"))
    side: Mapped[Side] = mapped_column(_enum(Side))
    order_type: Mapped[str] = mapped_column(String(16), default="market")
    quantity: Mapped[Decimal] = mapped_column(QTY)
    limit_price: Mapped[Decimal | None] = mapped_column(PRICE)
    stop_loss: Mapped[Decimal | None] = mapped_column(PRICE)
    take_profit: Mapped[Decimal | None] = mapped_column(PRICE)
    status: Mapped[OrderStatus] = mapped_column(_enum(OrderStatus), default=OrderStatus.pending)
    mode: Mapped[str] = mapped_column(String(8), default="paper")
    # Opening orders need an approved, unexpired, unused Risk Engine decision
    # (enforced by astra.risk.guard on every insert). Exits are reduce-only.
    risk_decision_id: Mapped[int | None] = mapped_column(ForeignKey("risk_decisions.id"))
    reduce_only: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    fill_price: Mapped[Decimal | None] = mapped_column(PRICE)
    filled_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    reason: Mapped[str | None] = mapped_column(String(32))  # entry | stop_loss | take_profit | manual | flatten
    rejection_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utc_now, onupdate=utc_now)


class Position(Base):
    __tablename__ = "positions"
    __table_args__ = (
        CheckConstraint(PAPER_ONLY, name="ck_position_paper_only"),
        CheckConstraint("quantity > 0", name="ck_position_qty"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"), index=True)
    direction: Mapped[Direction] = mapped_column(_enum(Direction))
    quantity: Mapped[Decimal] = mapped_column(QTY)
    avg_entry_price: Mapped[Decimal] = mapped_column(PRICE)
    stop_loss: Mapped[Decimal] = mapped_column(PRICE)
    take_profit: Mapped[Decimal | None] = mapped_column(PRICE)
    status: Mapped[PositionStatus] = mapped_column(_enum(PositionStatus), default=PositionStatus.open)
    mode: Mapped[str] = mapped_column(String(8), default="paper")
    opened_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utc_now)
    closed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    realized_pnl: Mapped[Decimal] = mapped_column(PRICE, default=0)  # net of entry and exit fees
    signal_id: Mapped[int | None] = mapped_column(ForeignKey("signals.id"))
    risk_decision_id: Mapped[int | None] = mapped_column(ForeignKey("risk_decisions.id"))
    timeframe: Mapped[str | None] = mapped_column(String(8))  # bars used to check stop/target touches
    initial_risk: Mapped[Decimal | None] = mapped_column(PRICE)  # |fill - stop| * qty at entry (1R)
    entry_fee: Mapped[Decimal | None] = mapped_column(PRICE)
    exit_price: Mapped[Decimal | None] = mapped_column(PRICE)
    exit_reason: Mapped[str | None] = mapped_column(String(32))
    last_checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class Trade(Base):
    """An executed (simulated) fill."""

    __tablename__ = "trades"
    __table_args__ = (
        CheckConstraint(PAPER_ONLY, name="ck_trade_paper_only"),
        CheckConstraint("quantity > 0", name="ck_trade_qty"),
        CheckConstraint("price > 0", name="ck_trade_price"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[int] = mapped_column(ForeignKey("orders.id"), index=True)
    position_id: Mapped[int | None] = mapped_column(ForeignKey("positions.id"))
    instrument_id: Mapped[int] = mapped_column(ForeignKey("instruments.id"))
    side: Mapped[Side] = mapped_column(_enum(Side))
    quantity: Mapped[Decimal] = mapped_column(QTY)
    price: Mapped[Decimal] = mapped_column(PRICE)
    fee: Mapped[Decimal] = mapped_column(PRICE, default=0)
    realized_pnl: Mapped[Decimal] = mapped_column(PRICE, default=0)
    price_source: Mapped[str] = mapped_column(String(64))  # which quote/candle priced the fill
    mode: Mapped[str] = mapped_column(String(8), default="paper")
    executed_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utc_now)


class PortfolioSnapshot(Base):
    __tablename__ = "portfolio_snapshots"

    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(UTCDateTime, default=utc_now, index=True)
    equity: Mapped[Decimal] = mapped_column(PRICE)
    cash: Mapped[Decimal] = mapped_column(PRICE)
    unrealized_pnl: Mapped[Decimal] = mapped_column(PRICE, default=0)
    realized_pnl: Mapped[Decimal] = mapped_column(PRICE, default=0)
    gross_exposure: Mapped[Decimal] = mapped_column(PRICE, default=0)
    open_risk: Mapped[Decimal] = mapped_column(PRICE, default=0)
    drawdown_pct: Mapped[float] = mapped_column(Float, default=0.0)
    peak_equity: Mapped[Decimal] = mapped_column(PRICE)


class RiskEvent(Base):
    __tablename__ = "risk_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(UTCDateTime, default=utc_now, index=True)
    rule: Mapped[str] = mapped_column(String(48))
    severity: Mapped[str] = mapped_column(String(16))  # info | warning | critical
    blocked: Mapped[bool] = mapped_column(Boolean, default=False)
    order_id: Mapped[int | None] = mapped_column(ForeignKey("orders.id"))
    message: Mapped[str] = mapped_column(Text)
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class RiskDecision(Base):
    """One Risk Engine evaluation of a proposed trade, with every rule checked."""

    __tablename__ = "risk_decisions"
    __table_args__ = (
        CheckConstraint("NOT approved OR quantity > 0", name="ck_risk_decision_qty"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    signal_id: Mapped[int | None] = mapped_column(ForeignKey("signals.id"), index=True)
    instrument_id: Mapped[int | None] = mapped_column(ForeignKey("instruments.id"))
    provider: Mapped[str] = mapped_column(String(32))
    symbol: Mapped[str] = mapped_column(String(32))
    timeframe: Mapped[str | None] = mapped_column(String(8))
    asset_class: Mapped[str] = mapped_column(String(16))
    direction: Mapped[Direction] = mapped_column(_enum(Direction))
    entry: Mapped[Decimal] = mapped_column(PRICE)
    stop_loss: Mapped[Decimal | None] = mapped_column(PRICE)
    take_profit: Mapped[Decimal | None] = mapped_column(PRICE)
    approved: Mapped[bool] = mapped_column(Boolean)
    quantity: Mapped[Decimal | None] = mapped_column(QTY)
    notional: Mapped[Decimal | None] = mapped_column(PRICE)
    risk_amount: Mapped[Decimal | None] = mapped_column(PRICE)
    risk_pct: Mapped[float | None] = mapped_column(Float)
    checks: Mapped[list[Any]] = mapped_column(JSON, default=list)
    sizing: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    state: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    limits: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    actor: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utc_now, index=True)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    consumed_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[datetime] = mapped_column(UTCDateTime, default=utc_now, index=True)
    actor: Mapped[str] = mapped_column(String(64))  # system | user | agent:<id>
    action: Mapped[str] = mapped_column(String(64))
    entity: Mapped[str | None] = mapped_column(String(32))
    entity_id: Mapped[str | None] = mapped_column(String(64))
    level: Mapped[str] = mapped_column(String(16), default="info")
    details: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)


class ProviderHealth(Base):
    __tablename__ = "provider_health"
    __table_args__ = (Index("ix_provider_health_prov_ts", "provider", "checked_at"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    provider: Mapped[str] = mapped_column(String(32))
    endpoint: Mapped[str] = mapped_column(String(256))
    status: Mapped[str] = mapped_column(String(16))  # up | down | degraded | unconfigured
    http_status: Mapped[int | None] = mapped_column(Integer)
    latency_ms: Mapped[float | None] = mapped_column(Float)
    error: Mapped[str | None] = mapped_column(Text)
    checked_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utc_now)


class BacktestRun(Base):
    """A stored Strategy Lab / Backtest Agent result, reproducible from
    (strategy, params, instrument, window, data_hash, costs)."""

    __tablename__ = "backtest_runs"

    id: Mapped[int] = mapped_column(primary_key=True)
    kind: Mapped[str] = mapped_column(String(16))  # single | optimization | walk_forward
    status: Mapped[str] = mapped_column(String(16), default="ok")  # ok | error
    strategy_name: Mapped[str] = mapped_column(String(64), index=True)
    strategy_version: Mapped[int] = mapped_column(Integer, default=1)
    params: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    provider: Mapped[str] = mapped_column(String(32))
    symbol: Mapped[str] = mapped_column(String(32))
    timeframe: Mapped[str] = mapped_column(String(8))
    asset_class: Mapped[str | None] = mapped_column(String(16))
    start: Mapped[datetime | None] = mapped_column(UTCDateTime)
    end: Mapped[datetime | None] = mapped_column(UTCDateTime)
    bars: Mapped[int] = mapped_column(Integer, default=0)
    data_hash: Mapped[str | None] = mapped_column(String(64))
    costs: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    config: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    metrics: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    equity: Mapped[list[Any]] = mapped_column(JSON, default=list)
    trades: Mapped[list[Any]] = mapped_column(JSON, default=list)
    extra: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    signal_id: Mapped[int | None] = mapped_column(ForeignKey("signals.id"))
    actor: Mapped[str] = mapped_column(String(64), default="user")
    error: Mapped[str | None] = mapped_column(Text)
    duration_ms: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utc_now, index=True)


class MacroObservation(Base):
    """Macro-economic series values (FRED). Missing values are stored as NULL."""

    __tablename__ = "macro_observations"
    __table_args__ = (UniqueConstraint("series_id", "date", name="uq_macro_obs"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    series_id: Mapped[str] = mapped_column(String(32), index=True)
    date: Mapped[datetime] = mapped_column(UTCDateTime)
    value: Mapped[Decimal | None] = mapped_column(PRICE)
    source: Mapped[str] = mapped_column(String(64))
    fetched_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utc_now)


class SystemState(Base):
    """Small key/value store for persistent switches (e.g. the kill switch)."""

    __tablename__ = "system_state"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utc_now, onupdate=utc_now)


ALL_TABLES = [m.__tablename__ for m in (
    Instrument, Candle, Quote, Signal, AgentRun, Strategy, Order, Position, Trade,
    PortfolioSnapshot, RiskEvent, RiskDecision, AuditLog, ProviderHealth, MacroObservation, BacktestRun, SystemState,
)]
