"""TEST FIXTURES ONLY: deterministic synthetic candles written straight to the
test database (source='test-fixture'). Never used outside tests."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import numpy as np

from astra.core.clock import utc_now
from astra.data.schemas import TIMEFRAMES
from astra.db.models import AssetClass, Candle, Instrument, MacroObservation
from astra.db.session import create_schema, session_scope


def closes(n: int, kind: str, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    t = np.arange(n)
    if kind == "sine":
        return 100 + 10 * np.sin(t / 12) + rng.normal(0, 0.3, n)
    if kind == "trend":
        return 100 * np.exp(np.cumsum(0.002 + rng.normal(0, 0.004, n)))
    return 100 * np.exp(np.cumsum(rng.normal(0, 0.01, n)))  # random walk


def seed_candles(provider: str, symbol: str, tf: str = "1h", n: int = 600, kind: str = "rw",
                 seed: int = 1, asset_class: AssetClass = AssetClass.crypto, age_bars: int = 0) -> None:
    create_schema()
    step = TIMEFRAMES[tf]
    now = utc_now()
    last_open = now - timedelta(seconds=now.timestamp() % step.total_seconds()) - step * (1 + age_bars)
    c = closes(n, kind, seed)
    o = np.concatenate([[c[0]], c[:-1]])
    with session_scope() as s:
        inst = Instrument(symbol=symbol, provider_symbol=symbol.replace("/", ""), provider=provider,
                          asset_class=asset_class)
        s.add(inst)
        s.flush()
        for i in range(n):
            hi, lo = max(o[i], c[i]) * 1.002, min(o[i], c[i]) * 0.998
            s.add(Candle(instrument_id=inst.id, timeframe=tf, open_time=last_open - step * (n - 1 - i),
                         open=Decimal(f"{o[i]:.6f}"), high=Decimal(f"{hi:.6f}"), low=Decimal(f"{lo:.6f}"),
                         close=Decimal(f"{c[i]:.6f}"), volume=Decimal(f"{1000 + (i % 7) * 10}"),
                         source="test-fixture"))


def seed_macro(values: dict[str, list[float]]) -> None:
    create_schema()
    now = utc_now().replace(hour=0, minute=0, second=0, microsecond=0)
    with session_scope() as s:
        for sid, vals in values.items():
            for i, v in enumerate(vals):
                s.add(MacroObservation(series_id=sid, date=now - timedelta(days=len(vals) - i),
                                       value=Decimal(str(v)), source="test-fixture"))
