from datetime import datetime
from decimal import Decimal

import pytest
from sqlalchemy import inspect, select, text
from sqlalchemy.exc import IntegrityError, StatementError

from astra.core.clock import utc_now
from astra.core.safety import LiveTradingForbidden
from astra.db.models import (
    ALL_TABLES, AssetClass, Candle, Instrument, Order, OrderStatus, Position, Direction, Side, Trade,
)
from astra.db.session import create_schema, get_engine, session_scope


@pytest.fixture
def schema():
    create_schema()


@pytest.fixture
def instrument(schema):
    with session_scope() as s:
        i = Instrument(symbol="BTC/USDT", provider_symbol="BTCUSDT", provider="binance",
                       asset_class=AssetClass.crypto, base="BTC", quote="USDT")
        s.add(i)
        s.flush()
        return i.id


def test_all_required_tables_created(schema):
    tables = set(inspect(get_engine()).get_table_names())
    required = {"instruments", "market_candles", "quotes", "signals", "agent_runs", "strategies",
                "orders", "positions", "trades", "portfolio_snapshots", "risk_events",
                "audit_logs", "provider_health"}
    assert required <= tables
    assert set(ALL_TABLES) <= tables


def test_order_live_mode_blocked_by_database(instrument):
    # ORM path: the risk guard refuses before the INSERT is sent.
    with pytest.raises(LiveTradingForbidden):
        with session_scope() as s:
            s.add(Order(instrument_id=instrument, side=Side.buy, quantity=Decimal("1"), mode="live",
                        reduce_only=True))
    # Raw SQL path (bypasses the ORM): the CHECK constraint still refuses it.
    with pytest.raises(IntegrityError):
        with get_engine().begin() as c:
            c.execute(text("INSERT INTO orders (instrument_id, side, order_type, quantity, status, mode, "
                           "reduce_only, created_at, updated_at) VALUES (:i, 'buy', 'market', 1, 'pending', "
                           "'live', 1, '2026-01-01 00:00:00+00:00', '2026-01-01 00:00:00+00:00')"),
                      {"i": instrument})


def test_position_and_trade_live_mode_blocked(instrument):
    with pytest.raises(IntegrityError):
        with session_scope() as s:
            s.add(Position(instrument_id=instrument, direction=Direction.long, quantity=Decimal(1),
                           avg_entry_price=Decimal(1), stop_loss=Decimal("0.9"), mode="live"))
    with session_scope() as s:
        o = Order(instrument_id=instrument, side=Side.buy, quantity=Decimal(1), reduce_only=True)
        s.add(o)
        s.flush()
        oid = o.id
    with pytest.raises(IntegrityError):
        with session_scope() as s:
            s.add(Trade(order_id=oid, instrument_id=instrument, side=Side.buy, quantity=Decimal(1),
                        price=Decimal(1), price_source="test", mode="live"))


def test_paper_order_persists_with_defaults(instrument):
    with session_scope() as s:
        s.add(Order(instrument_id=instrument, side=Side.buy, quantity=Decimal("0.5"), reduce_only=True))
    with session_scope() as s:
        o = s.scalars(select(Order)).one()
        assert o.mode == "paper" and o.status == OrderStatus.pending
        assert o.created_at.tzinfo is not None


def test_naive_datetime_rejected(instrument):
    with pytest.raises(StatementError):
        with session_scope() as s:
            s.add(Candle(instrument_id=instrument, timeframe="1h", open_time=datetime(2026, 1, 1),
                         open=1, high=1, low=1, close=1, volume=0, source="t"))


def test_candle_constraints(instrument):
    t = utc_now()
    with session_scope() as s:
        s.add(Candle(instrument_id=instrument, timeframe="1h", open_time=t, open=Decimal("100"),
                     high=Decimal("110"), low=Decimal("95"), close=Decimal("105"),
                     volume=Decimal("3.5"), source="binance:/api/v3/klines"))
    with pytest.raises(IntegrityError):  # duplicate candle
        with session_scope() as s:
            s.add(Candle(instrument_id=instrument, timeframe="1h", open_time=t, open=1, high=1,
                         low=1, close=1, volume=0, source="dup"))
    with pytest.raises(IntegrityError):  # high < low
        with session_scope() as s:
            s.add(Candle(instrument_id=instrument, timeframe="4h", open_time=t, open=1, high=1,
                         low=2, close=1, volume=0, source="bad"))
    with session_scope() as s:
        c = s.scalars(select(Candle)).one()
        assert c.close == Decimal("105") and c.open_time == t


def test_foreign_keys_enforced(schema):
    with pytest.raises(IntegrityError):
        with session_scope() as s:
            s.add(Order(instrument_id=999, side=Side.buy, quantity=Decimal(1), reduce_only=True))
