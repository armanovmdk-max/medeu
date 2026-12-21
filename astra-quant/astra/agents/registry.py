"""The 16 ASTRA agents, in registration order (ties in the dependency order
are broken by this order, so cycles are deterministic)."""

from __future__ import annotations

from astra.agents.base import Agent
from astra.agents.impl.analysts import (
    CryptoAnalyst, EquityAnalyst, ForexAnalyst, FundamentalAnalyst, MacroAnalyst, QuantResearcher,
    SentimentAgent, TechnicalAnalyst,
)
from astra.agents.impl.control import Auditor, Commander, ExecutionAgent, RiskManager
from astra.agents.impl.data_agents import MarketScanner, WhaleTracker
from astra.agents.impl.strategy import BacktestAgent, StrategyBuilder

AGENT_CLASSES: list[type[Agent]] = [
    MarketScanner, MacroAnalyst, TechnicalAnalyst, QuantResearcher, WhaleTracker,
    CryptoAnalyst, ForexAnalyst, EquityAnalyst, FundamentalAnalyst, SentimentAgent,
    StrategyBuilder, BacktestAgent, RiskManager, ExecutionAgent, Commander, Auditor,
]


def build_agents() -> list[Agent]:
    return [cls() for cls in AGENT_CLASSES]
