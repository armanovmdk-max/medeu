"""Per-cycle context: the universe, data access (database first, network
refresh via the market-data service), and results of agents already run."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any

import pandas as pd
from sqlalchemy import select

from astra.analytics.calendar import max_staleness, periods_per_year  # noqa: F401  (re-exported)
from astra.core.clock import utc_now
from astra.db.models import AssetClass, Instrument, MacroObservation
from astra.db.session import session_scope

if TYPE_CHECKING:
    from astra.agents.base import AgentResult
    from astra.ai.provider import AIProvider
    from astra.core.config import RiskLimits, Settings
    from astra.data.service import MarketDataService


@dataclass(frozen=True)
class UniverseItem:
    provider: str
    symbol: str
    timeframe: str

    @property
    def key(self) -> str:
        return f"{self.provider}:{self.symbol}:{self.timeframe}"

    @classmethod
    def parse(cls, key: str) -> UniverseItem:
        p, s, tf = key.split(":")
        return cls(p, s, tf)


@dataclass
class CycleContext:
    cycle_id: str
    settings: Settings
    risk_limits: RiskLimits
    universe: list[UniverseItem]
    market: MarketDataService | None = None
    ai: AIProvider | None = None
    started_at: datetime = field(default_factory=utc_now)
    results: dict[str, AgentResult] = field(default_factory=dict)
    _candles: dict[str, pd.DataFrame] = field(default_factory=dict)

    # ----- upstream results ------------------------------------------------
    def status(self, agent_id: str) -> str:
        r = self.results.get(agent_id)
        return r.status.value if r else "not run"

    def ok(self, agent_id: str) -> bool:
        return self.status(agent_id) == "ok"

    def out(self, agent_id: str) -> dict[str, Any] | None:
        return self.results[agent_id].outputs if self.ok(agent_id) else None

    # ----- data access (database) ------------------------------------------
    def asset_class(self, item: UniverseItem) -> str | None:
        with session_scope() as s:
            ac = s.scalar(select(Instrument.asset_class).where(Instrument.provider == item.provider,
                                                               Instrument.symbol == item.symbol))
            return ac.value if ac else None

    def candles(self, item: UniverseItem, limit: int | None = None) -> pd.DataFrame:
        """Stored closed candles, oldest first, UTC index, float columns."""
        limit = limit or self.settings.agent_history_bars
        ck = f"{item.key}#{limit}"
        if ck not in self._candles:
            from astra.data.service import candles_frame

            df = candles_frame(item.provider, item.symbol, item.timeframe, limit)
            self._candles[ck] = df
        return self._candles[ck]

    def macro(self, series_id: str, limit: int = 400) -> pd.Series:
        with session_scope() as s:
            rows = s.execute(select(MacroObservation.date, MacroObservation.value)
                             .where(MacroObservation.series_id == series_id)
                             .order_by(MacroObservation.date.desc()).limit(limit)).all()
        ser = pd.Series({pd.Timestamp(d): float(v) for d, v in rows[::-1] if v is not None},
                        dtype=float)
        return ser.sort_index()


ASSET_CLASSES = {a.value for a in AssetClass}
