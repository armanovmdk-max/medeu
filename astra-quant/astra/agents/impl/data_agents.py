"""Market Scanner and Whale Tracker: the agents that touch market data first."""

from __future__ import annotations

from typing import Any, Literal

import numpy as np
from pydantic import BaseModel

from astra.agents.base import Agent, Blocked
from astra.agents.context import CycleContext, UniverseItem, max_staleness
from astra.analytics import indicators as ind
from astra.core.clock import utc_now
from astra.data.providers.binance import BinanceAdapter
from astra.data.schemas import TIMEFRAMES


class ScanItem(BaseModel):
    key: str
    provider: str
    symbol: str
    timeframe: str
    asset_class: str | None
    status: Literal["eligible", "insufficient_data", "stale", "unavailable"]
    reason: str | None = None
    bars: int = 0
    last_candle: str | None = None
    age_hours: float | None = None
    fetch: dict[str, Any] | None = None
    metrics: dict[str, float | None] = {}


class ScannerOutput(BaseModel):
    refreshed: bool
    items: list[ScanItem]
    watchlist: list[str]
    ranking: list[dict[str, Any]]


class MarketScanner(Agent):
    id = "market_scanner"
    name = "Market Scanner"
    description = "Refreshes market data for the universe, checks it and builds the watchlist."
    responsibilities = [
        "Fetch the latest closed candles for every universe instrument",
        "Reject instruments with too little or stale data",
        "Measure volatility (ATR%), momentum and traded value",
        "Rank eligible instruments by volatility-adjusted momentum",
    ]
    Output = ScannerOutput

    async def execute(self, ctx: CycleContext) -> dict:
        s = ctx.settings
        refresh = bool(s.agent_refresh_data and ctx.market)
        items: list[ScanItem] = []
        for u in ctx.universe:
            fetch, unavailable = None, None
            if refresh:
                adapter = ctx.market.adapters.get(u.provider)
                if adapter is None:
                    unavailable = f"unknown provider {u.provider!r}"
                elif not adapter.configured:
                    unavailable = f"{u.provider} not configured (no API key)"
                else:
                    try:
                        r = await ctx.market.ingest_candles(u.provider, u.symbol, u.timeframe,
                                                            s.agent_history_bars)
                        fetch = {"received": r["received"], "inserted": r["inserted"],
                                 "rejected": len(r["validation"]["rejected"])}
                    except Exception as e:
                        fetch = {"error": f"{type(e).__name__}: {e}"[:300]}
                        self.note(f"fetch failed for {u.key}", "warning", error=fetch["error"])
            df = ctx.candles(u)
            ac = ctx.asset_class(u)
            if ac is None and ctx.market and u.provider in ctx.market.adapters:
                try:  # classify from the symbol alone (no network) so coverage reports are accurate
                    ac = ctx.market.adapters[u.provider].instrument(u.symbol).asset_class.value
                except ValueError:
                    ac = None
            self.input(u.key, df, {"bars": len(df), "last": df.index[-1] if len(df) else None})
            items.append(self._assess(u, df, ac, fetch, unavailable, s.agent_min_bars))

        eligible = [i for i in items if i.status == "eligible"]
        if not eligible:
            raise Blocked("no instrument has enough fresh data: " +
                          "; ".join(f"{i.key}: {i.reason}" for i in items)[:800])
        ranking = sorted(
            ({"key": i.key, "score": round(i.metrics["momentum_20"] / i.metrics["atr_pct"], 4)}
             for i in eligible if i.metrics.get("atr_pct")),
            key=lambda x: (-abs(x["score"]), x["key"]))
        self.note(f"{len(eligible)}/{len(items)} instruments eligible")
        return {"refreshed": refresh, "items": items, "watchlist": sorted(i.key for i in eligible),
                "ranking": ranking}

    def _assess(self, u: UniverseItem, df, ac, fetch, unavailable, min_bars) -> ScanItem:
        base = dict(key=u.key, provider=u.provider, symbol=u.symbol, timeframe=u.timeframe,
                    asset_class=ac, fetch=fetch, bars=len(df))
        if df.empty:
            return ScanItem(**base, status="unavailable",
                            reason=unavailable or (fetch or {}).get("error") or "no stored data")
        last = df.index[-1].to_pydatetime()
        age = utc_now() - (last + TIMEFRAMES[u.timeframe])
        base.update(last_candle=last.isoformat(), age_hours=round(age.total_seconds() / 3600, 2))
        c = df["close"]
        a = ind.atr(df["high"], df["low"], c)
        vol = df["volume"]
        base["metrics"] = {
            "close": float(c.iloc[-1]),
            "atr_pct": float(a.iloc[-1] / c.iloc[-1]) if len(df) > 15 else None,
            "momentum_20": float(c.iloc[-1] / c.iloc[-21] - 1) if len(df) > 21 else None,
            "traded_value_24": float((c * vol).iloc[-24:].sum()) if vol.sum() > 0 else None,
            "gaps": int((df.index.to_series().diff() > TIMEFRAMES[u.timeframe]).sum()),
        }
        if len(df) < min_bars:
            return ScanItem(**base, status="insufficient_data", reason=f"{len(df)} bars < {min_bars}")
        if ac is None or age > max_staleness(ac, u.timeframe):
            return ScanItem(**base, status="stale", reason=f"last closed candle {base['age_hours']} h old")
        return ScanItem(**base, status="eligible")


class WhaleOutput(BaseModel):
    large_trades: dict[str, dict[str, Any]]
    volume_anomalies: list[dict[str, Any]]
    notes: list[str]


class WhaleTracker(Agent):
    id = "whale_tracker"
    name = "Whale Tracker"
    description = "Detects unusually large trades and volume spikes."
    responsibilities = [
        "Pull recent Binance aggregated trades and isolate large prints",
        "Net large buy vs sell aggressor flow",
        "Flag candles whose volume is > 3 standard deviations above normal",
    ]
    requires = ("market_scanner",)
    Output = WhaleOutput
    MIN_NOTIONAL = 100_000.0

    async def execute(self, ctx: CycleContext) -> dict:
        watch = [UniverseItem.parse(k) for k in ctx.out("market_scanner")["watchlist"]]
        self.input("watchlist", [u.key for u in watch])
        notes = ["Large trades: Binance aggregated trades (last 1000), notional in quote currency "
                 "(USDT treated as USD). No on-chain data is integrated."]
        large: dict[str, dict] = {}
        adapter = ctx.market.adapters.get("binance") if ctx.market else None
        for sym in sorted({u.symbol for u in watch if u.provider == "binance"}):
            if not isinstance(adapter, BinanceAdapter) or not adapter.configured:
                notes.append("Binance adapter unavailable: large-trade scan skipped")
                break
            try:
                trades = await adapter.fetch_agg_trades(sym, 1000)
            except Exception as e:
                self.note(f"aggTrades failed for {sym}", "warning", error=str(e)[:200])
                continue
            self.input(f"aggTrades:{sym}", [[str(t["price"]), str(t["qty"]), t["time"], t["aggressor"]]
                                             for t in trades], {"trades": len(trades)})
            notional = np.array([float(t["price"] * t["qty"]) for t in trades])
            if not len(notional):
                continue
            thr = max(self.MIN_NOTIONAL, float(np.percentile(notional, 99)))
            big = [(t, n) for t, n in zip(trades, notional) if n >= thr]
            buy = sum(n for t, n in big if t["aggressor"] == "buy")
            sell = sum(n for t, n in big if t["aggressor"] == "sell")
            large[sym] = {
                "window_start": trades[0]["time"], "window_end": trades[-1]["time"],
                "threshold": round(thr, 2), "count": len(big), "buy_notional": round(buy, 2),
                "sell_notional": round(sell, 2), "net_notional": round(buy - sell, 2),
                "largest": round(max((n for _, n in big), default=0.0), 2),
                "flow": "buy" if buy > sell * 1.2 else "sell" if sell > buy * 1.2 else "balanced",
            }
        anomalies = []
        for u in watch:
            v = ctx.candles(u)["volume"]
            if v.sum() <= 0 or len(v) < 60:
                continue
            z = ind.zscore_last(v, 50)
            if z == z and z > 3:
                anomalies.append({"key": u.key, "volume_z": round(z, 2), "candle": ctx.candles(u).index[-1]})
        self.note(f"large-trade scan on {len(large)} symbols, {len(anomalies)} volume anomalies")
        return {"large_trades": large, "volume_anomalies": anomalies, "notes": notes}
