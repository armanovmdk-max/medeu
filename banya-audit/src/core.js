/* Banya audit — pure calculation core. No DOM, no storage: testable in Node.
   Rule of the core: a missing value is null (unknown), never 0. */
(function (root) {
  'use strict';

  const INCOME_CATS = {
    visits: 'Посещения', rent: 'Аренда', services: 'Доп. услуги',
    goods: 'Продажа товаров', other_in: 'Другие поступления', unclassified_in: 'Не классифицировано'
  };
  const EXPENSE_CATS = {
    electricity: 'Электроэнергия', water: 'Вода', gas: 'Газ / отопление', salary: 'Зарплаты',
    purchases: 'Закупки', repair: 'Ремонт', maintenance: 'Обслуживание', taxes: 'Налоги',
    other_out: 'Прочие расходы', unclassified_out: 'Не классифицировано'
  };
  const KINDS = { income: 'Доход', expense: 'Расход', visits: 'Посещения (кол-во)', total: 'Итог в тетради', note: 'Заметка' };
  const STATUSES = { recognized: 'Распознано', review: 'Ожидает проверки', confirmed: 'Подтверждено', rejected: 'Отклонено' };
  const MONTHS = ['Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь', 'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь'];
  const MONTHS_SHORT = ['янв', 'фев', 'мар', 'апр', 'май', 'июн', 'июл', 'авг', 'сен', 'окт', 'ноя', 'дек'];

  const DEFAULT_SETTINGS = {
    currency: '₸',
    years: [2024, 2025, 2026],
    directCats: ['electricity', 'water', 'gas', 'purchases'],
    variableCats: ['electricity', 'water', 'gas', 'purchases'],
    purchasePrice: null,
    extraInvest: null,
    repairReservePct: 5,
    multiples: [2, 3, 4],
    scenarios: {
      optimistic: { rev: 10, cost: 0 },
      realistic: { rev: 0, cost: 0 },
      pessimistic: { rev: -15, cost: 10 }
    }
  };

  /* ---------- numbers & dates ---------- */
  const isNum = (v) => typeof v === 'number' && isFinite(v);
  const r2 = (v) => (isNum(v) ? Math.round(v * 100) / 100 : v);
  const sum = (a) => a.reduce((s, v) => s + (isNum(v) ? v : 0), 0);
  const div = (a, b) => (isNum(a) && isNum(b) && b !== 0 ? a / b : null);
  const pct = (a, b) => { const d = div(a, b); return d === null ? null : d * 100; };
  const change = (cur, prev) => (isNum(cur) && isNum(prev) && prev !== 0 ? ((cur - prev) / Math.abs(prev)) * 100 : null);

  function parseNum(v) {
    if (v === null || v === undefined) return null;
    if (isNum(v)) return v;
    const s = String(v).replace(/\s| /g, '').replace(',', '.').replace(/[^\d.\-]/g, '');
    if (!s || s === '-' || s === '.') return null;
    const n = Number(s);
    return isFinite(n) ? n : null;
  }

  function validDate(s) {
    if (typeof s !== 'string' || !/^\d{4}-\d{2}-\d{2}$/.test(s)) return false;
    const [y, m, d] = s.split('-').map(Number);
    const t = new Date(Date.UTC(y, m - 1, d));
    return t.getUTCFullYear() === y && t.getUTCMonth() === m - 1 && t.getUTCDate() === d;
  }
  const dUTC = (s) => { const [y, m, d] = s.split('-').map(Number); return Date.UTC(y, m - 1, d); };
  const fromUTC = (t) => { const x = new Date(t); return x.getUTCFullYear() + '-' + String(x.getUTCMonth() + 1).padStart(2, '0') + '-' + String(x.getUTCDate()).padStart(2, '0'); };
  const daysBetween = (a, b) => Math.round((dUTC(b) - dUTC(a)) / 864e5) + 1;
  const daysInMonth = (y, m) => new Date(Date.UTC(y, m, 0)).getUTCDate();

  function isoWeek(s) {
    const t = new Date(dUTC(s));
    const day = t.getUTCDay() || 7;
    t.setUTCDate(t.getUTCDate() + 4 - day);
    const y = t.getUTCFullYear();
    const w = Math.ceil(((t - Date.UTC(y, 0, 1)) / 864e5 + 1) / 7);
    return y + '-W' + String(w).padStart(2, '0');
  }
  function weekStart(s) { const t = new Date(dUTC(s)); const day = t.getUTCDay() || 7; return fromUTC(t.getTime() - (day - 1) * 864e5); }
  const keyOf = {
    day: (s) => s,
    week: (s) => isoWeek(s),
    month: (s) => s.slice(0, 7),
    quarter: (s) => s.slice(0, 4) + '-Q' + (Math.floor((Number(s.slice(5, 7)) - 1) / 3) + 1),
    year: (s) => s.slice(0, 4)
  };
  function labelOf(level, key, sample) {
    if (level === 'day') { const [y, m, d] = key.split('-'); return Number(d) + ' ' + MONTHS_SHORT[Number(m) - 1] + ' ' + y; }
    if (level === 'week') { const ws = weekStart(sample); const we = fromUTC(dUTC(ws) + 6 * 864e5); return 'Нед. ' + key.slice(6) + ' · ' + shortDate(ws) + '–' + shortDate(we) + ' ' + key.slice(0, 4); }
    if (level === 'month') return MONTHS[Number(key.slice(5, 7)) - 1] + ' ' + key.slice(0, 4);
    if (level === 'quarter') return key.slice(6) + ' кв. ' + key.slice(0, 4);
    return key;
  }
  function shortDate(s) { const [, m, d] = s.split('-'); return d + '.' + m; }

  /* ---------- entry selection ---------- */
  function usable(e, includeUnconfirmed) {
    if (!e || e.status === 'rejected') return false;
    if (e.status !== 'confirmed' && !includeUnconfirmed) return false;
    return validDate(e.date);
  }
  function select(entries, opts) {
    opts = opts || {};
    return entries.filter((e) => usable(e, opts.includeUnconfirmed) && (!opts.year || e.date.slice(0, 4) === String(opts.year)));
  }

  /* ---------- aggregation ---------- */
  function emptyBucket(key) {
    return { key, inc: 0, exp: 0, hasInc: false, hasExp: false, visitors: 0, hasVis: false, regulars: 0, visForRegulars: 0, revOnVisDays: 0, visOnInc: 0,
      incCats: {}, expCats: {}, days: new Set(), incDays: new Set(), expDays: new Set(), first: null, last: null };
  }

  function byDay(entries) {
    const map = new Map();
    for (const e of entries) {
      let b = map.get(e.date);
      if (!b) { b = emptyBucket(e.date); map.set(e.date, b); }
      const amt = parseNum(e.amount);
      if (e.kind === 'income' && isNum(amt)) {
        b.inc += amt; b.hasInc = true;
        const c = INCOME_CATS[e.category] ? e.category : 'unclassified_in';
        b.incCats[c] = (b.incCats[c] || 0) + amt;
      } else if (e.kind === 'expense' && isNum(amt)) {
        b.exp += amt; b.hasExp = true;
        const c = EXPENSE_CATS[e.category] ? e.category : 'unclassified_out';
        b.expCats[c] = (b.expCats[c] || 0) + amt;
      }
      const v = parseNum(e.visitors);
      if ((e.kind === 'income' || e.kind === 'visits') && isNum(v)) {
        b.visitors += v; b.hasVis = true;
        const rg = parseNum(e.regulars);
        if (isNum(rg)) { b.regulars += rg; b.visForRegulars += v; }
      }
    }
    for (const b of map.values()) if (b.hasVis && b.hasInc) { b.revOnVisDays = b.inc; b.visOnInc = b.visitors; }
    return map;
  }

  function finalize(b, level) {
    const days = b.days.size;
    return {
      key: b.key, level, label: labelOf(level, b.key, b.first), first: b.first, last: b.last,
      revenue: b.hasInc ? r2(b.inc) : null,
      expenses: b.hasExp ? r2(b.exp) : null,
      profit: b.hasInc && b.hasExp ? r2(b.inc - b.exp) : null,
      profitStatus: b.hasInc && b.hasExp ? 'actual' : (b.hasInc || b.hasExp ? 'partial' : 'none'),
      margin: b.hasInc && b.hasExp ? pct(b.inc - b.exp, b.inc) : null,
      visitors: b.hasVis ? b.visitors : null,
      avgCheck: b.visOnInc > 0 ? div(b.revOnVisDays, b.visOnInc) : null,
      regularsShare: b.visForRegulars > 0 ? pct(b.regulars, b.visForRegulars) : null,
      incCats: b.incCats, expCats: b.expCats,
      days, incDays: b.incDays.size, expDays: b.expDays.size
    };
  }

  function group(dayMap, level) {
    const map = new Map();
    const keys = [...dayMap.keys()].sort();
    for (const d of keys) {
      const src = dayMap.get(d);
      const k = keyOf[level](d);
      let b = map.get(k);
      if (!b) { b = emptyBucket(k); b.first = d; map.set(k, b); }
      b.last = d;
      b.days.add(d);
      if (src.hasInc) { b.inc += src.inc; b.hasInc = true; b.incDays.add(d); }
      if (src.hasExp) { b.exp += src.exp; b.hasExp = true; b.expDays.add(d); }
      if (src.hasVis) { b.visitors += src.visitors; b.hasVis = true; b.revOnVisDays += src.revOnVisDays; b.visOnInc += src.visOnInc; }
      b.regulars += src.regulars; b.visForRegulars += src.visForRegulars;
      for (const c in src.incCats) b.incCats[c] = (b.incCats[c] || 0) + src.incCats[c];
      for (const c in src.expCats) b.expCats[c] = (b.expCats[c] || 0) + src.expCats[c];
    }
    return [...map.values()].map((b) => finalize(b, level));
  }

  function series(entries, opts) {
    const dm = byDay(select(entries, opts));
    return { day: group(dm, 'day'), week: group(dm, 'week'), month: group(dm, 'month'), quarter: group(dm, 'quarter'), year: group(dm, 'year') };
  }

  /* ---------- KPIs ---------- */
  function kpis(entries, settings, opts) {
    settings = Object.assign({}, DEFAULT_SETTINGS, settings || {});
    const sel = select(entries, opts);
    const s = series(entries, opts);
    const days = s.day;
    const dates = days.map((d) => d.key);
    const period = dates.length ? { from: dates[0], to: dates[dates.length - 1] } : null;
    const calendarDays = period ? daysBetween(period.from, period.to) : 0;
    const incDays = days.filter((d) => d.revenue !== null).length;
    const revenue = days.some((d) => d.revenue !== null) ? r2(sum(days.map((d) => d.revenue))) : null;
    const expenses = days.some((d) => d.expenses !== null) ? r2(sum(days.map((d) => d.expenses))) : null;

    const months = s.month;
    const actualMonths = months.filter((m) => m.profitStatus === 'actual');
    const revActual = sum(actualMonths.map((m) => m.revenue));
    const expActual = sum(actualMonths.map((m) => m.expenses));
    const directActual = sum(actualMonths.map((m) => sum(settings.directCats.map((c) => m.expCats[c] || 0))));
    const netProfitActual = actualMonths.length ? r2(revActual - expActual) : null;

    const weeksWithInc = s.week.filter((w) => w.revenue !== null).length;
    const monthsWithInc = months.filter((m) => m.revenue !== null);
    const partialMonths = monthsWithInc.filter((m) => {
      const y = Number(m.key.slice(0, 4)), mo = Number(m.key.slice(5, 7));
      return m.incDays < daysInMonth(y, mo) * 0.5;
    });

    let visitors = null, revOnVis = 0, regulars = 0, visForReg = 0, visDays = 0;
    for (const d of days) {
      if (d.visitors !== null) { visitors = (visitors || 0) + d.visitors; visDays++; if (d.revenue !== null) revOnVis += d.revenue; }
    }
    const byDayRaw = byDay(sel);
    for (const b of byDayRaw.values()) { regulars += b.regulars; visForReg += b.visForRegulars; }
    const visOnIncDays = days.filter((d) => d.visitors !== null && d.revenue !== null).reduce((a, d) => a + d.visitors, 0);

    return {
      period, calendarDays, recordedDays: days.length, incDays,
      coverage: calendarDays ? incDays / calendarDays : null,
      revenue, expenses,
      estProfit: revenue !== null && expenses !== null ? r2(revenue - expenses) : null,
      netProfitActual,
      actualMonths: actualMonths.length, monthsTotal: months.length,
      revenueActualMonths: actualMonths.length ? r2(revActual) : null,
      expensesActualMonths: actualMonths.length ? r2(expActual) : null,
      grossProfit: actualMonths.length ? r2(revActual - directActual) : null,
      opProfit: netProfitActual,
      margin: actualMonths.length ? pct(revActual - expActual, revActual) : null,
      grossMargin: actualMonths.length ? pct(revActual - directActual, revActual) : null,
      avgDay: div(revenue, incDays),
      avgWeek: div(revenue, weeksWithInc), weeksWithInc,
      avgMonth: div(revenue, monthsWithInc.length), monthsWithInc: monthsWithInc.length, partialMonths: partialMonths.map((m) => m.key),
      avgMonthlyProfit: actualMonths.length ? div(revActual - expActual, actualMonths.length) : null,
      visitors, visDays,
      avgCheck: visOnIncDays > 0 ? div(revOnVis, visOnIncDays) : null,
      regularsShare: visForReg > 0 ? pct(regulars, visForReg) : null,
      incomeByCat: catTotals(sel, 'income'), expenseByCat: catTotals(sel, 'expense'),
      entryCount: sel.length
    };
  }

  function catTotals(sel, kind) {
    const cats = kind === 'income' ? INCOME_CATS : EXPENSE_CATS;
    const fb = kind === 'income' ? 'unclassified_in' : 'unclassified_out';
    const out = {};
    for (const e of sel) {
      if (e.kind !== kind) continue;
      const a = parseNum(e.amount);
      if (!isNum(a)) continue;
      const c = cats[e.category] ? e.category : fb;
      out[c] = r2((out[c] || 0) + a);
    }
    return out;
  }

  /* ---------- extremes, seasonality, trends ---------- */
  function extremes(s) {
    const pick = (arr, f, dir) => arr.filter((x) => f(x) !== null).sort((a, b) => dir * (f(b) - f(a)))[0] || null;
    const wActual = s.week.filter((w) => w.profitStatus === 'actual');
    const mActual = s.month.filter((m) => m.profitStatus === 'actual');
    return {
      bestWeekProfit: pick(wActual, (x) => x.profit, 1),
      worstWeekProfit: pick(wActual, (x) => x.profit, -1),
      bestWeekRevenue: pick(s.week, (x) => x.revenue, 1),
      worstWeekRevenue: pick(s.week, (x) => x.revenue, -1),
      bestMonthProfit: pick(mActual, (x) => x.profit, 1),
      worstMonthProfit: pick(mActual, (x) => x.profit, -1),
      lossMonths: mActual.filter((m) => m.profit < 0),
      bestMonthRevenue: pick(s.month, (x) => x.revenue, 1),
      worstMonthRevenue: pick(s.month, (x) => x.revenue, -1)
    };
  }

  function seasonality(s) {
    const out = MONTHS.map((name, i) => ({ month: i + 1, name, revenue: [], visitors: [], profit: [] }));
    for (const m of s.month) {
      const i = Number(m.key.slice(5, 7)) - 1;
      if (m.revenue !== null) out[i].revenue.push(m.revenue);
      if (m.visitors !== null) out[i].visitors.push(m.visitors);
      if (m.profit !== null) out[i].profit.push(m.profit);
    }
    return out.map((o) => ({
      month: o.month, name: o.name, years: o.revenue.length,
      avgRevenue: o.revenue.length ? sum(o.revenue) / o.revenue.length : null,
      avgVisitors: o.visitors.length ? sum(o.visitors) / o.visitors.length : null,
      avgProfit: o.profit.length ? sum(o.profit) / o.profit.length : null
    }));
  }

  function yearCompare(entries, settings, opts) {
    settings = Object.assign({}, DEFAULT_SETTINGS, settings || {});
    const rows = settings.years.map((y) => ({ year: y, k: kpis(entries, settings, Object.assign({}, opts, { year: y })) }));
    const metrics = [
      ['revenue', 'Выручка', 'money'], ['expenses', 'Расходы', 'money'], ['netProfitActual', 'Прибыль (факт, полные месяцы)', 'money'],
      ['margin', 'Рентабельность', 'pct'], ['visitors', 'Посещения', 'int'], ['avgCheck', 'Средний чек', 'money'],
      ['avgMonth', 'Средняя выручка в месяц', 'money'], ['incDays', 'Дней с записями выручки', 'int'], ['actualMonths', 'Месяцев с полными данными', 'int']
    ];
    return {
      years: settings.years,
      rows: metrics.map(([key, label, fmt]) => {
        const vals = rows.map((r) => (r.k[key] === undefined ? null : r.k[key]));
        const zeroIsUnknown = key === 'incDays' || key === 'actualMonths' ? false : true;
        const norm = vals.map((v, i) => (zeroIsUnknown && rows[i].k.entryCount === 0 ? null : v));
        return { key, label, fmt, values: norm, changes: norm.map((v, i) => (i === 0 ? null : (fmt === 'pct' ? (isNum(v) && isNum(norm[i - 1]) ? v - norm[i - 1] : null) : change(v, norm[i - 1])))) };
      }),
      coverage: rows.map((r) => ({ year: r.year, period: r.k.period, coverage: r.k.coverage, incDays: r.k.incDays, partialMonths: r.k.partialMonths }))
    };
  }

  function expenseTrends(s) {
    const years = s.year.map((y) => y.key);
    const out = [];
    for (const c of Object.keys(EXPENSE_CATS)) {
      const perYear = years.map((y) => {
        const ms = s.month.filter((m) => m.key.startsWith(y) && m.expenses !== null);
        const total = sum(ms.map((m) => m.expCats[c] || 0));
        const withCat = ms.filter((m) => m.expCats[c]).length;
        return { year: y, total: withCat ? r2(total) : null, months: ms.length, monthlyAvg: ms.length && withCat ? total / ms.length : null };
      });
      const known = perYear.filter((p) => p.monthlyAvg !== null);
      if (!known.length) continue;
      let trend = null;
      if (known.length >= 2) trend = change(known[known.length - 1].monthlyAvg, known[known.length - 2].monthlyAvg);
      out.push({ cat: c, label: EXPENSE_CATS[c], perYear, trend });
    }
    return out.sort((a, b) => (b.trend ?? -1e9) - (a.trend ?? -1e9));
  }

  /* Months where a usually-recorded expense category is absent: likely missing data. */
  function missingCategories(s) {
    const mExp = s.month.filter((m) => m.expenses !== null);
    if (mExp.length < 3) return [];
    const out = [];
    for (const c of Object.keys(EXPENSE_CATS)) {
      if (c.startsWith('unclassified')) continue;
      const present = mExp.filter((m) => m.expCats[c]);
      if (present.length / mExp.length >= 0.5 && present.length < mExp.length) {
        out.push({ cat: c, label: EXPENSE_CATS[c], missing: mExp.filter((m) => !m.expCats[c]).map((m) => m.key) });
      }
    }
    return out;
  }

  /* ---------- arithmetic checks against totals written in the notebook ---------- */
  function arithmeticChecks(entries) {
    const out = [];
    const live = entries.filter((e) => e.status !== 'rejected');
    for (const t of live) {
      if (t.kind !== 'total') continue;
      const stated = parseNum(t.amount);
      if (!isNum(stated)) continue;
      const scope = t.totalScope || 'income';
      const same = live.filter((e) => e !== t && e.pageId === t.pageId && (t.date ? e.date === t.date : true) && e.kind !== 'note' && !(e.flags || []).includes('not_in_total'));
      let computed;
      if (scope === 'balance') computed = sum(same.filter((e) => e.kind === 'income').map((e) => parseNum(e.amount))) - sum(same.filter((e) => e.kind === 'expense').map((e) => parseNum(e.amount)));
      else if (scope === 'visitors') computed = sum(same.map((e) => parseNum(e.visitors)));
      else computed = sum(same.filter((e) => e.kind === scope).map((e) => parseNum(e.amount)));
      const items = scope === 'visitors' ? same.filter((e) => isNum(parseNum(e.visitors))).length : same.filter((e) => (scope === 'balance' ? (e.kind === 'income' || e.kind === 'expense') : e.kind === scope)).length;
      const diff = r2(stated - computed);
      out.push({ id: t.id, pageId: t.pageId, date: t.date, scope, stated, computed: r2(computed), diff, items, ok: Math.abs(diff) <= 2 });
    }
    return out;
  }

  /* ---------- duplicate detection ---------- */
  function pageSignature(entries, pageId) {
    return entries.filter((e) => e.pageId === pageId && e.status !== 'rejected' && isNum(parseNum(e.amount)))
      .map((e) => (e.date || '?') + '|' + parseNum(e.amount));
  }
  function similarPages(entries, pageId) {
    const a = new Set(pageSignature(entries, pageId));
    if (a.size < 3) return [];
    const others = [...new Set(entries.map((e) => e.pageId).filter((p) => p && p !== pageId))];
    const out = [];
    for (const p of others) {
      const b = new Set(pageSignature(entries, p));
      if (b.size < 3) continue;
      let inter = 0; for (const x of a) if (b.has(x)) inter++;
      const j = inter / (a.size + b.size - inter);
      if (j >= 0.6) out.push({ pageId: p, similarity: j });
    }
    return out.sort((x, y) => y.similarity - x.similarity);
  }
  /* Same date + same amount + same kind already present elsewhere. */
  function duplicateEntryHints(entries) {
    const seen = new Map(); const out = [];
    for (const e of entries) {
      if (e.status === 'rejected' || !e.date || !isNum(parseNum(e.amount))) continue;
      const k = e.date + '|' + e.kind + '|' + parseNum(e.amount);
      if (seen.has(k) && seen.get(k).pageId !== e.pageId) out.push({ a: seen.get(k).id, b: e.id, key: k });
      else seen.set(k, e);
    }
    return out;
  }

  /* ---------- data quality ---------- */
  function quality(entries, pages) {
    const by = { recognized: 0, review: 0, confirmed: 0, rejected: 0 };
    let unclear = 0, noDate = 0, unclassified = 0, unconfirmedAmount = 0, confirmedAmount = 0;
    for (const e of entries) {
      by[e.status] = (by[e.status] || 0) + 1;
      if (e.status === 'rejected') continue;
      if (e.flags && e.flags.includes('illegible')) unclear++;
      if (!validDate(e.date) && (e.kind === 'income' || e.kind === 'expense')) noDate++;
      if ((e.kind === 'income' && (!e.category || e.category === 'unclassified_in')) || (e.kind === 'expense' && (!e.category || e.category === 'unclassified_out'))) unclassified++;
      const a = parseNum(e.amount);
      if ((e.kind === 'income' || e.kind === 'expense') && isNum(a)) { if (e.status === 'confirmed') confirmedAmount += Math.abs(a); else unconfirmedAmount += Math.abs(a); }
    }
    const pagesBy = {};
    for (const p of pages || []) { const st = pageStatus(p, entries); pagesBy[st] = (pagesBy[st] || 0) + 1; }
    return { by, total: entries.length, unclear, noDate, unclassified, pagesBy, pages: (pages || []).length,
      confirmedShare: confirmedAmount + unconfirmedAmount ? confirmedAmount / (confirmedAmount + unconfirmedAmount) : null };
  }

  function pageStatus(p, entries) {
    if (p.status === 'rejected') return 'rejected';
    const es = entries.filter((e) => e.pageId === p.id);
    if (!p.ocrAt && !es.length) return 'uploaded';
    if (!es.length) return p.status || 'review';
    const live = es.filter((e) => e.status !== 'rejected');
    if (live.length && live.every((e) => e.status === 'confirmed')) return 'confirmed';
    if (!live.length) return 'rejected';
    if (es.some((e) => e.status === 'review')) return 'review';
    return 'recognized';
  }

  /* ---------- investment ---------- */
  function investment(k, s, settings) {
    settings = Object.assign({}, DEFAULT_SETTINGS, settings || {});
    const price = parseNum(settings.purchasePrice);
    const extra = parseNum(settings.extraInvest) || 0;
    const am = s.month.filter((m) => m.profitStatus === 'actual');
    const n = am.length;
    const res = { months: n, price, extra, ok: n > 0 };
    if (!n) return res;
    const rev = sum(am.map((m) => m.revenue)) / n;
    const exp = sum(am.map((m) => m.expenses)) / n;
    const profit = rev - exp;
    const reserve = rev * (Number(settings.repairReservePct) || 0) / 100;
    const adj = profit - reserve;
    const totalInvest = isNum(price) ? price + extra : null;
    const fixedCats = Object.keys(EXPENSE_CATS).filter((c) => !settings.variableCats.includes(c));
    const fixed = sum(am.map((m) => sum(fixedCats.map((c) => m.expCats[c] || 0)))) / n;
    const variable = sum(am.map((m) => sum(settings.variableCats.map((c) => m.expCats[c] || 0)))) / n;
    const varRatio = rev > 0 ? variable / rev : null;
    const beRevenue = varRatio !== null && varRatio < 1 && fixed > 0 ? fixed / (1 - varRatio) : null; // no fixed costs recorded -> unknown, not 0
    const monthsProfit = am.map((m) => m.profit);
    const mean = profit;
    const sd = Math.sqrt(sum(monthsProfit.map((p) => (p - mean) ** 2)) / n);
    const scen = {};
    for (const key of ['optimistic', 'realistic', 'pessimistic']) {
      const sc = settings.scenarios[key];
      const r = rev * (1 + sc.rev / 100), e = exp * (1 + sc.cost / 100);
      const mp = r - e - r * (Number(settings.repairReservePct) || 0) / 100;
      scen[key] = {
        rev: r, exp: e, monthly: mp, annual: mp * 12,
        paybackMonths: isNum(price) && mp > 0 ? price / mp : null,
        paybackAllMonths: isNum(totalInvest) && mp > 0 ? totalInvest / mp : null,
        roi: isNum(totalInvest) && totalInvest > 0 ? (mp * 12) / totalInvest * 100 : null
      };
    }
    return Object.assign(res, {
      avgRevenue: rev, avgExpenses: exp, monthlyProfit: profit, annualProfit: profit * 12,
      reserve, adjMonthly: adj, adjAnnual: adj * 12, profitSd: sd, lossMonths: am.filter((m) => m.profit < 0).length,
      paybackMonths: isNum(price) && profit > 0 ? price / profit : null,
      paybackAdjMonths: isNum(totalInvest) && adj > 0 ? totalInvest / adj : null,
      roi: isNum(totalInvest) && totalInvest > 0 ? (adj * 12) / totalInvest * 100 : null,
      totalInvest, fixed, variable, varRatio, beRevenue,
      beVisitors: beRevenue !== null && isNum(k.avgCheck) && k.avgCheck > 0 ? beRevenue / k.avgCheck : null,
      safetyMargin: beRevenue !== null && rev > 0 ? (rev - beRevenue) / rev * 100 : null,
      valuation: settings.multiples.map((m) => ({ multiple: m, value: adj > 0 ? adj * 12 * m - extra : null })),
      scenarios: scen
    });
  }

  /* ---------- risks ---------- */
  function risks(ctx) {
    const { k, s, q, checks, inv, trends, missing, dupes, settings } = ctx;
    const out = [];
    const add = (level, title, detail) => out.push({ level, title, detail });
    if (!k.entryCount) { add('high', 'Нет подтверждённых данных', 'Все показатели неизвестны, пока записи из тетради не загружены и не подтверждены.'); return out; }
    if (q.by.review + q.by.recognized > 0) add(q.by.review > 0 ? 'high' : 'mid', 'Есть неподтверждённые записи', `${q.by.review} ожидают проверки, ${q.by.recognized} распознаны, но не подтверждены. В расчёты не входят.`);
    if (k.coverage !== null && k.coverage < 0.7) add('high', 'Неполная история выручки', `Записи о выручке есть за ${k.incDays} из ${k.calendarDays} дней периода (${Math.round(k.coverage * 100)}%). Пробелы могут скрывать слабые периоды.`);
    if (k.monthsTotal && k.actualMonths < k.monthsTotal) add('mid', 'Не во всех месяцах есть и доходы, и расходы', `Полные данные — ${k.actualMonths} из ${k.monthsTotal} мес. Прибыль считается только по полным месяцам.`);
    const exp = k.expenseByCat || {};
    const absent = ['salary', 'taxes', 'electricity', 'water', 'gas'].filter((c) => !exp[c]);
    if (absent.length) add('high', 'В тетради не найдены важные статьи расходов', absent.map((c) => EXPENSE_CATS[c]).join(', ') + ' — если они не записаны, реальная прибыль ниже расчётной. Запросите у продавца счета и квитанции.');
    const bad = (checks || []).filter((c) => !c.ok);
    if (bad.length) add('high', 'Итоги в тетради не сходятся с суммой строк', `${bad.length} расхождений. Возможны ошибки распознавания или в самой тетради.`);
    if (missing && missing.length) add('mid', 'Пропуски регулярных расходов', missing.map((m) => `${m.label}: нет в ${m.missing.length} мес.`).join('; '));
    if (dupes && dupes.length) add('mid', 'Возможные повторы записей', `${dupes.length} совпадений «дата + сумма» на разных страницах. Проверьте, не внесена ли страница дважды.`);
    const up = (trends || []).filter((t) => t.trend !== null && t.trend > 10);
    if (up.length) add('mid', 'Растущие расходы', up.map((t) => `${t.label} +${Math.round(t.trend)}%`).join(', '));
    const yr = s.year.filter((y) => y.revenue !== null);
    if (yr.length >= 2) {
      const a = yr[yr.length - 2], b = yr[yr.length - 1];
      const ad = Math.max(1, a.incDays), bd = Math.max(1, b.incDays);
      const ch = change(b.revenue / bd, a.revenue / ad);
      if (ch !== null && ch < -5) add('high', 'Снижение выручки', `Средняя выручка за день с записью: ${b.key} к ${a.key} ${Math.round(ch)}%.`);
    }
    if (inv && inv.ok) {
      if (inv.lossMonths) add('mid', 'Убыточные месяцы', `${inv.lossMonths} из ${inv.months} полных месяцев убыточны.`);
      if (inv.monthlyProfit > 0 && inv.profitSd > inv.monthlyProfit) add('mid', 'Высокая волатильность прибыли', 'Разброс месячной прибыли больше её среднего значения.');
      if (inv.safetyMargin !== null && inv.safetyMargin < 20) add('high', 'Близко к точке безубыточности', `Запас прочности ${Math.round(inv.safetyMargin)}% от выручки.`);
    }
    if (k.visitors === null) add('low', 'Нет данных о посетителях', 'Средний чек и точку безубыточности в посетителях рассчитать нельзя.');
    add('low', 'Источник — рукописная тетрадь', 'Записи не подтверждены банковскими выписками, кассой или налоговой отчётностью. Сверьте ключевые месяцы с документами.');
    if (!isNum(parseNum(settings && settings.purchasePrice))) add('low', 'Не указана цена покупки', 'Срок окупаемости и доходность не рассчитываются.');
    return out;
  }

  /* ---------- everything at once ---------- */
  function analyze(entries, pages, settings, opts) {
    settings = Object.assign({}, DEFAULT_SETTINGS, settings || {});
    opts = opts || {};
    const s = series(entries, opts);
    const k = kpis(entries, settings, opts);
    const q = quality(entries, pages);
    const checks = arithmeticChecks(entries);
    const trends = expenseTrends(s);
    const missing = missingCategories(s);
    const dupes = duplicateEntryHints(entries);
    const inv = investment(k, s, settings);
    const ex = extremes(s);
    const seas = seasonality(s);
    const cmp = yearCompare(entries, settings, { includeUnconfirmed: opts.includeUnconfirmed });
    const rk = risks({ k, s, q, checks, inv, trends, missing, dupes, settings });
    return { s, k, q, checks, trends, missing, dupes, inv, ex, seas, cmp, risks: rk, settings, opts };
  }

  const api = { INCOME_CATS, EXPENSE_CATS, KINDS, STATUSES, MONTHS, MONTHS_SHORT, DEFAULT_SETTINGS,
    parseNum, validDate, isoWeek, weekStart, daysBetween, change, select, series, kpis, extremes, seasonality,
    yearCompare, expenseTrends, missingCategories, arithmeticChecks, similarPages, duplicateEntryHints, quality,
    pageStatus, investment, risks, analyze, labelOf };
  if (typeof module !== 'undefined' && module.exports) module.exports = api; else root.Core = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
