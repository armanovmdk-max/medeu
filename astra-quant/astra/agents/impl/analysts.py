"""Analysis agents. Every number comes from stored market or macro data via
deterministic formulas documented in each function."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
from pydantic import BaseModel

from astra.agents.base import Agent, Blocked, fingerprint
from astra.agents.context import CycleContext, UniverseItem, periods_per_year
from astra.analytics import indicators as ind


def _f(x) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return None if np.isnan(v) or np.isinf(v) else round(v, 6)


def _sign(x: float) -> int:
    return 0 if x != x or x == 0 else (1 if x > 0 else -1)


def _bias(score: float, band: float = 0.3) -> str:
    return "bullish" if score > band else "bearish" if score < -band else "neutral"


# ---------------------------------------------------------------- technical
def technical_snapshot(df: pd.DataFrame) -> dict[str, Any]:
    """Indicator snapshot at the last closed candle.

    trend    = mean(sign(close-EMA50), sign(EMA50-EMA200), sign(EMA20-EMA50))      in [-1, 1]
    momentum = 0.5*clip((RSI14-50)/25, -1, 1) + 0.5*sign(MACD histogram)           in [-1, 1]
    score    = 0.6*trend + 0.4*momentum
    """
    c, h, lo = df["close"], df["high"], df["low"]
    e20, e50, e200 = ind.ema(c, 20), ind.ema(c, 50), ind.ema(c, 200)
    r, a = ind.rsi(c), ind.atr(h, lo, c)
    m, bb, dx = ind.macd(c), ind.bollinger(c), ind.adx(h, lo, c)
    last = lambda s: float(s.iloc[-1])  # noqa: E731
    close = last(c)
    trend = (_sign(close - last(e50)) + _sign(last(e50) - last(e200)) + _sign(last(e20) - last(e50))) / 3
    rsi_v = last(r)
    momentum = 0.5 * float(np.clip((rsi_v - 50) / 25, -1, 1)) + 0.5 * _sign(last(m["hist"]))
    score = 0.6 * trend + 0.4 * momentum
    return {
        "as_of": df.index[-1].isoformat(), "close": _f(close),
        "ema20": _f(last(e20)), "ema50": _f(last(e50)), "ema200": _f(last(e200)),
        "rsi14": _f(rsi_v), "atr14": _f(last(a)), "atr_pct": _f(last(a) / close),
        "macd_hist": _f(last(m["hist"])), "bb_pct_b": _f(last(bb["pct_b"])), "adx14": _f(last(dx["adx"])),
        "support_20": _f(lo.iloc[-20:].min()), "resistance_20": _f(h.iloc[-20:].max()),
        "trend_score": _f(trend), "momentum_score": _f(momentum), "score": _f(score), "bias": _bias(score),
    }


class TechOutput(BaseModel):
    instruments: dict[str, dict[str, Any]]


class TechnicalAnalyst(Agent):
    id = "technical_analyst"
    name = "Technical Analyst"
    description = "Computes indicators and a technical score for each watchlist instrument."
    responsibilities = ["EMA 20/50/200 trend structure", "RSI, MACD, Bollinger %B, ADX, ATR",
                        "20-bar support/resistance", "Combined technical score in [-1, 1] and bias"]
    requires = ("market_scanner",)
    Output = TechOutput

    async def execute(self, ctx: CycleContext) -> dict:
        out = {}
        for key in ctx.out("market_scanner")["watchlist"]:
            df = ctx.candles(UniverseItem.parse(key))
            self.input(key, df, {"bars": len(df), "last": df.index[-1]})
            out[key] = technical_snapshot(df)
        return {"instruments": out}


# ---------------------------------------------------------------- quant
class QuantOutput(BaseModel):
    instruments: dict[str, dict[str, Any]]
    correlations: dict[str, dict[str, dict[str, float | None]]]
    correlated_pairs: list[dict[str, Any]]


class QuantResearcher(Agent):
    id = "quant_researcher"
    name = "Quant Researcher"
    description = "Statistical profile of returns, market regime and cross-instrument correlation."
    responsibilities = ["Annualised volatility, skew, kurtosis, autocorrelation",
                        "Variance-ratio regime: trending / mean-reverting / random walk",
                        "Return correlation matrix per timeframe; pairs above the risk threshold"]
    requires = ("market_scanner",)
    Output = QuantOutput
    WINDOW = 300

    async def execute(self, ctx: CycleContext) -> dict:
        scan = {i["key"]: i for i in ctx.out("market_scanner")["items"]}
        rets: dict[str, pd.Series] = {}
        out = {}
        for key in ctx.out("market_scanner")["watchlist"]:
            u = UniverseItem.parse(key)
            df = ctx.candles(u)
            self.input(key, df["close"], {"bars": len(df)})
            r = ind.log_returns(df["close"]).iloc[-self.WINDOW:]
            rets[key] = r
            vr = ind.variance_ratio(r, 4)
            regime = ("trending" if vr > 1.1 else "mean_reverting" if vr < 0.9 else "random_walk") \
                if vr == vr else "unknown"
            out[key] = {"n": len(r), "ann_vol": _f(r.std(ddof=1) * np.sqrt(periods_per_year(
                scan[key]["asset_class"], u.timeframe))), "skew": _f(r.skew()), "kurtosis": _f(r.kurt()),
                "autocorr_1": _f(r.autocorr(1)), "variance_ratio_4": _f(vr), "regime": regime}
        corr, pairs = {}, []
        thr = ctx.risk_limits.correlation_threshold
        for tf in sorted({UniverseItem.parse(k).timeframe for k in rets}):
            keys = sorted(k for k in rets if k.endswith(f":{tf}"))
            if len(keys) < 2:
                continue
            frame = pd.concat({k: rets[k] for k in keys}, axis=1).dropna()
            if len(frame) < 100:
                self.note(f"{tf}: only {len(frame)} overlapping returns, correlation skipped", "warning")
                continue
            m = frame.corr()
            corr[tf] = {a: {b: _f(m.loc[a, b]) for b in keys} for a in keys}
            for i, a in enumerate(keys):
                for b in keys[i + 1:]:
                    if abs(m.loc[a, b]) >= thr:
                        pairs.append({"a": a, "b": b, "corr": _f(m.loc[a, b]), "overlap": len(frame)})
        return {"instruments": out, "correlations": corr, "correlated_pairs": pairs}


# ---------------------------------------------------------------- macro
class MacroOutput(BaseModel):
    series: dict[str, dict[str, Any]]
    regime: str
    regime_score: float
    components: dict[str, float]
    refreshed: list[str]


class MacroAnalyst(Agent):
    id = "macro_analyst"
    name = "Macro Analyst"
    description = "Reads FRED macro series and classifies the risk regime."
    responsibilities = ["Fed funds, 2y/10y yields, 10y-2y curve, VIX, trade-weighted dollar",
                        "Risk regime: risk_on / neutral / risk_off with explicit components"]
    Output = MacroOutput

    async def execute(self, ctx: CycleContext) -> dict:
        wanted = ctx.settings.macro_series_list()
        refreshed = []
        fred = ctx.market.adapters.get("fred") if ctx.market else None
        if ctx.settings.agent_refresh_data and fred is not None and fred.configured:
            for sid in wanted:
                try:
                    await ctx.market.ingest_macro(sid, 400)
                    refreshed.append(sid)
                except Exception as e:
                    self.note(f"FRED {sid} refresh failed", "warning", error=str(e)[:200])
        data = {sid: ctx.macro(sid) for sid in wanted}
        data = {k: v for k, v in data.items() if len(v)}
        if not data:
            raise Blocked("no macro data: FRED API key not configured (ASTRA_FRED_API_KEY) "
                          "and nothing stored")
        series = {}
        for sid, s in data.items():
            self.input(sid, s, {"obs": len(s), "last": s.index[-1]})
            prev = s.iloc[-21] if len(s) > 21 else s.iloc[0]
            series[sid] = {"last": _f(s.iloc[-1]), "date": s.index[-1].date().isoformat(),
                           "change_20obs": _f(s.iloc[-1] - prev)}
        comp: dict[str, float] = {}
        if "VIXCLS" in series:
            v = series["VIXCLS"]["last"]
            comp["vix"] = 1.0 if v < 15 else -1.0 if v > 25 else 0.0
        if "T10Y2Y" in series:
            comp["curve"] = -0.5 if series["T10Y2Y"]["last"] < 0 else 0.25
        if "DTWEXBGS" in series:
            comp["dollar"] = -0.25 if series["DTWEXBGS"]["change_20obs"] > 0 else 0.25
        if "FEDFUNDS" in series:
            comp["policy"] = -0.25 if series["FEDFUNDS"]["change_20obs"] > 0 else 0.25
        score = round(sum(comp.values()) / max(len(comp), 1), 4)
        regime = "risk_on" if score > 0.2 else "risk_off" if score < -0.2 else "neutral"
        missing = sorted(set(wanted) - set(data))
        if missing:
            self.note(f"missing macro series: {missing}", "warning")
        return {"series": series, "regime": regime, "regime_score": score, "components": comp,
                "refreshed": refreshed}


# ---------------------------------------------------------------- market analysts
class ViewsOutput(BaseModel):
    views: dict[str, dict[str, Any]]
    context: dict[str, Any]


def _views(agent: Agent, ctx: CycleContext, classes: set[str]) -> dict[str, dict[str, Any]]:
    """Per-instrument view: bias from the technical score; conviction =
    |score| scaled by regime fit (x1.0 if trending and |score|>0.3, else x0.7)."""
    scan = {i["key"]: i for i in ctx.out("market_scanner")["items"]}
    tech = ctx.out("technical_analyst")["instruments"]
    quant = (ctx.out("quant_researcher") or {}).get("instruments", {})
    keys = [k for k in tech if scan[k]["asset_class"] in classes]
    if not keys:
        raise Blocked(f"no eligible {'/'.join(sorted(classes))} instruments in the watchlist "
                      "(provider not configured or no fresh data)")
    views = {}
    for k in keys:
        t, q = tech[k], quant.get(k, {})
        agent.input(k, {"tech": t, "quant": q})
        fit = 1.0 if q.get("regime") == "trending" and abs(t["score"]) > 0.3 else 0.7
        drivers = [f"technical score {t['score']:+.2f} ({t['bias']})", f"RSI {t['rsi14']:.1f}",
                   f"ADX {t['adx14']:.1f}" if t["adx14"] is not None else "ADX n/a"]
        if q.get("regime"):
            drivers.append(f"regime {q['regime']} (VR {q.get('variance_ratio_4')})")
        views[k] = {"bias": t["bias"], "conviction": round(min(1.0, abs(t["score"]) * fit), 3),
                    "drivers": drivers}
    return views


class CryptoAnalyst(Agent):
    id = "crypto_analyst"
    name = "Crypto Analyst"
    description = "Crypto market view: technicals, regime, large-trade flow, cross-exchange basis."
    responsibilities = ["Bias and conviction per crypto instrument",
                        "Adjust conviction by large-trade flow (Whale Tracker)",
                        "Binance USDT vs Kraken USD price basis"]
    requires = ("market_scanner", "technical_analyst")
    uses = ("quant_researcher", "whale_tracker")
    Output = ViewsOutput

    async def execute(self, ctx: CycleContext) -> dict:
        views = _views(self, ctx, {"crypto"})
        whales = (ctx.out("whale_tracker") or {}).get("large_trades", {})
        for k, v in views.items():
            flow = whales.get(UniverseItem.parse(k).symbol, {}).get("flow")
            if flow in ("buy", "sell"):
                agrees = (flow == "buy") == (v["bias"] == "bullish") and v["bias"] != "neutral"
                v["conviction"] = round(min(1.0, max(0.0, v["conviction"] + (0.1 if agrees else -0.1))), 3)
                v["drivers"].append(f"large-trade flow: {flow}")
        basis = {}
        tech = ctx.out("technical_analyst")["instruments"]
        for k in views:
            u = UniverseItem.parse(k)
            if u.provider != "binance" or not u.symbol.endswith("/USDT"):
                continue
            kk = f"kraken:{u.symbol.replace('/USDT', '/USD')}:{u.timeframe}"
            if kk in tech and tech[kk]["as_of"] == tech[k]["as_of"]:
                basis[u.symbol.split("/")[0]] = {
                    "as_of": tech[k]["as_of"],
                    "binance_usdt": tech[k]["close"], "kraken_usd": tech[kk]["close"],
                    "basis_bps": _f((tech[k]["close"] / tech[kk]["close"] - 1) * 1e4)}
        return {"views": views, "context": {"basis": basis, "whale_flow_used": bool(whales)}}


class ForexAnalyst(Agent):
    id = "forex_analyst"
    name = "Forex Analyst"
    description = "FX and commodity view with US-dollar macro context."
    responsibilities = ["Bias and conviction per FX pair and commodity",
                        "Check views against the trade-weighted dollar trend (FRED)"]
    requires = ("market_scanner", "technical_analyst")
    uses = ("quant_researcher", "macro_analyst")
    Output = ViewsOutput

    async def execute(self, ctx: CycleContext) -> dict:
        views = _views(self, ctx, {"forex", "commodity"})
        macro = ctx.out("macro_analyst")
        dollar = None
        if macro and "DTWEXBGS" in macro["series"]:
            dollar = "rising" if macro["series"]["DTWEXBGS"]["change_20obs"] > 0 else "falling"
            for k, v in views.items():
                sym = UniverseItem.parse(k).symbol
                usd_quote = sym.endswith("/USD")
                if v["bias"] != "neutral" and (usd_quote or sym.startswith("USD/")):
                    usd_up_view = (v["bias"] == "bearish") == usd_quote
                    v["drivers"].append(f"USD {dollar}: view {'agrees' if usd_up_view == (dollar == 'rising') else 'conflicts'}")
        return {"views": views, "context": {"dollar_trend": dollar}}


class EquityAnalyst(Agent):
    id = "equity_analyst"
    name = "Equity Analyst"
    description = "Stocks and ETFs view with volatility-regime context."
    responsibilities = ["Bias and conviction per stock/ETF", "Reduce conviction in a risk_off regime"]
    requires = ("market_scanner", "technical_analyst")
    uses = ("quant_researcher", "macro_analyst", "fundamental_analyst")
    Output = ViewsOutput

    async def execute(self, ctx: CycleContext) -> dict:
        views = _views(self, ctx, {"stock", "etf"})
        macro = ctx.out("macro_analyst")
        if macro and macro["regime"] == "risk_off":
            for v in views.values():
                if v["bias"] == "bullish":
                    v["conviction"] = round(v["conviction"] * 0.7, 3)
                    v["drivers"].append("macro regime risk_off: long conviction reduced 30%")
        return {"views": views, "context": {"macro_regime": macro["regime"] if macro else None,
                                            "fundamentals": ctx.status("fundamental_analyst")}}


class FundOutput(BaseModel):
    companies: dict[str, Any]


class FundamentalAnalyst(Agent):
    id = "fundamental_analyst"
    name = "Fundamental Analyst"
    description = "Company fundamentals (valuation, growth, balance sheet) for equities."
    responsibilities = ["Valuation and earnings metrics for stocks", "Flag deteriorating fundamentals"]
    requires = ("market_scanner",)
    Output = FundOutput

    async def execute(self, ctx: CycleContext) -> dict:
        equities = [i["key"] for i in ctx.out("market_scanner")["items"]
                    if i["asset_class"] in ("stock", "etf")]
        self.input("equities", equities)
        raise Blocked("no fundamentals data source is integrated (needs a fundamentals provider, "
                      "e.g. a paid Twelve Data plan); "
                      f"{len(equities)} equity instruments in universe left without fundamentals")


# ---------------------------------------------------------------- sentiment
class SentOutput(BaseModel):
    by_asset_class: dict[str, dict[str, Any]]
    overall: dict[str, Any]
    source: str


class SentimentAgent(Agent):
    id = "sentiment_agent"
    name = "Sentiment Agent"
    description = "Market-derived sentiment: breadth, momentum and volatility."
    responsibilities = ["Breadth: share of instruments above EMA50",
                        "Average RSI and share with positive 20-bar momentum",
                        "Combine with VIX when macro data is available"]
    requires = ("market_scanner", "technical_analyst")
    uses = ("macro_analyst",)
    Output = SentOutput

    async def execute(self, ctx: CycleContext) -> dict:
        scan = {i["key"]: i for i in ctx.out("market_scanner")["items"]}
        tech = ctx.out("technical_analyst")["instruments"]
        self.input("technical", {k: (t["close"], t["ema50"], t["rsi14"]) for k, t in tech.items()})
        groups: dict[str, list[str]] = {}
        for k in tech:
            groups.setdefault(scan[k]["asset_class"], []).append(k)

        def index(keys: list[str]) -> dict[str, Any]:
            breadth = np.mean([tech[k]["close"] > tech[k]["ema50"] for k in keys])
            rsi = np.mean([tech[k]["rsi14"] for k in keys])
            adv = np.mean([(scan[k]["metrics"].get("momentum_20") or 0) > 0 for k in keys])
            idx = (2 * breadth - 1 + float(np.clip((rsi - 50) / 25, -1, 1)) + 2 * adv - 1) / 3
            return {"n": len(keys), "breadth": _f(breadth), "avg_rsi": _f(rsi), "advancing": _f(adv),
                    "index": _f(idx), "label": _bias(idx, 0.25)}

        by = {ac: index(keys) for ac, keys in sorted(groups.items())}
        overall = index(list(tech))
        macro = ctx.out("macro_analyst")
        if macro and "vix" in macro["components"]:
            overall["vix_component"] = macro["components"]["vix"]
            overall["index"] = _f(0.8 * overall["index"] + 0.2 * macro["components"]["vix"])
            overall["label"] = _bias(overall["index"], 0.25)
        return {"by_asset_class": by, "overall": overall,
                "source": "price-derived (breadth/RSI/momentum, VIX if available); "
                          "no news or social-media feed is integrated"}


def tech_fingerprint(snap: dict) -> str:
    return fingerprint(snap)
