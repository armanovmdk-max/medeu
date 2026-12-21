// TradingView Lightweight Charts™ wrappers (library vendored in /vendor).
/* global LightweightCharts */

const BASE = {
  layout: { background: { type: "solid", color: "#0e141d" }, textColor: "#8796a8", fontFamily: "Consolas, monospace",
    fontSize: 11, attributionLogo: true },
  grid: { vertLines: { color: "#141e2a" }, horzLines: { color: "#141e2a" } },
  rightPriceScale: { borderColor: "#1b2633" },
  timeScale: { borderColor: "#1b2633", timeVisible: true, secondsVisible: false },
  crosshair: { mode: 0 },
};

function autoResize(chart, el) {
  const ro = new ResizeObserver(() => chart.applyOptions({ width: el.clientWidth, height: el.clientHeight }));
  ro.observe(el);
  return ro;
}

/** EMA identical to the backend (recursion from the first value, first n-1 values hidden). */
export function ema(values, n) {
  const a = 2 / (n + 1);
  const out = [];
  let e = null;
  values.forEach((v, i) => {
    e = e === null ? v : a * v + (1 - a) * e;
    out.push(i >= n - 1 ? e : null);
  });
  return out;
}

export function priceChart(el, { emas = [20, 50, 200] } = {}) {
  const chart = LightweightCharts.createChart(el, { ...BASE, width: el.clientWidth, height: el.clientHeight });
  const candles = chart.addCandlestickSeries({ upColor: "#26a69a", downColor: "#ef5350", borderVisible: false,
    wickUpColor: "#26a69a", wickDownColor: "#ef5350" });
  const volume = chart.addHistogramSeries({ priceFormat: { type: "volume" }, priceScaleId: "vol" });
  chart.priceScale("vol").applyOptions({ scaleMargins: { top: 0.82, bottom: 0 } });
  const colors = { 20: "#f5b301", 50: "#3fa7ff", 200: "#b07cff" };
  const emaSeries = emas.map((n) => [n, chart.addLineSeries({ color: colors[n] || "#888", lineWidth: 1,
    priceLineVisible: false, lastValueVisible: false, title: `EMA${n}` })]);
  let lines = [];
  const ro = autoResize(chart, el);
  return {
    chart,
    setData(rows) {
      candles.setData(rows.map((r) => ({ time: r.time, open: r.open, high: r.high, low: r.low, close: r.close })));
      volume.setData(rows.map((r) => ({ time: r.time, value: r.volume, color: r.close >= r.open ? "#26a69a55" : "#ef535055" })));
      const closes = rows.map((r) => r.close);
      for (const [n, s] of emaSeries) {
        const e = ema(closes, n);
        s.setData(rows.map((r, i) => (e[i] === null ? { time: r.time } : { time: r.time, value: e[i] })));
      }
      chart.timeScale().fitContent();
    },
    /** [{price, color, title, style}] horizontal lines (entry / stop / target) */
    setLines(list) {
      lines.forEach((l) => candles.removePriceLine(l));
      lines = list.map((l) => candles.createPriceLine({ price: l.price, color: l.color, lineWidth: 1,
        lineStyle: l.style ?? 2, axisLabelVisible: true, title: l.title }));
    },
    setMarkers(m) { candles.setMarkers([...m].sort((a, b) => a.time - b.time)); },
    destroy() { ro.disconnect(); chart.remove(); },
  };
}

/** series: [{data:[{time,value}], color, title, area?}] */
export function lineChart(el, series, { percent = false } = {}) {
  const chart = LightweightCharts.createChart(el, { ...BASE, width: el.clientWidth, height: el.clientHeight,
    timeScale: { ...BASE.timeScale, timeVisible: true } });
  const made = series.map((s) => {
    const opts = { lineWidth: 2, priceLineVisible: false, title: s.title || "",
      priceFormat: percent ? { type: "percent" } : { type: "price", precision: 2, minMove: 0.01 } };
    const ser = s.area
      ? chart.addAreaSeries({ ...opts, lineColor: s.color, topColor: s.color + "44", bottomColor: s.color + "05" })
      : chart.addLineSeries({ ...opts, color: s.color });
    ser.setData(dedupe(s.data));
    return ser;
  });
  chart.timeScale().fitContent();
  const ro = autoResize(chart, el);
  return { chart, series: made, destroy() { ro.disconnect(); chart.remove(); } };
}

/** Lightweight Charts needs strictly increasing time: keep the last value per second. */
export function dedupe(points) {
  const m = new Map();
  for (const p of points) if (p.value !== null && p.value !== undefined) m.set(p.time, p);
  return [...m.values()].sort((a, b) => a.time - b.time);
}
export const toUnix = (iso) => Math.floor(new Date(iso).getTime() / 1000);
