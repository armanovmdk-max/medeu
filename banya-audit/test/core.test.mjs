// Run: node --test banya-audit/test
// Synthetic fixture only — NOT real bathhouse data. Expected values computed by hand.
import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
const C = createRequire(import.meta.url)('../src/core.js');

let n = 0;
const E = (o) => Object.assign({ id: 'e' + ++n, pageId: 'p1', status: 'confirmed', kind: 'income', category: 'visits' }, o);

// Jan 2024: 3 income days (10 000, 12 000, 8 000) visitors 10/12/8, expenses 5 000 electricity + 3 000 salary
// Feb 2024: 2 income days (20 000, 10 000) visitors 15/10, expense 4 000 electricity
// Mar 2024: income only 5 000 (no expenses -> partial month)
// Jan 2025: income 15 000 visitors 10, expense 6 000 electricity
const fixture = () => { n = 0; return [
  E({ date: '2024-01-05', amount: 10000, visitors: 10, regulars: 4 }),
  E({ date: '2024-01-06', amount: 12000, visitors: 12, regulars: 6 }),
  E({ date: '2024-01-07', amount: 8000, visitors: 8 }),
  E({ date: '2024-01-31', kind: 'expense', category: 'electricity', amount: 5000 }),
  E({ date: '2024-01-31', kind: 'expense', category: 'salary', amount: 3000 }),
  E({ date: '2024-02-10', amount: 20000, visitors: 15, pageId: 'p2' }),
  E({ date: '2024-02-11', amount: 10000, visitors: 10, pageId: 'p2' }),
  E({ date: '2024-02-28', kind: 'expense', category: 'electricity', amount: 4000, pageId: 'p2' }),
  E({ date: '2024-03-01', amount: 5000, pageId: 'p3' }),
  E({ date: '2025-01-10', amount: 15000, visitors: 10, pageId: 'p4' }),
  E({ date: '2025-01-31', kind: 'expense', category: 'electricity', amount: 6000, pageId: 'p4' }),
  // must be ignored by default:
  E({ date: '2024-01-08', amount: 99999, status: 'review' }),
  E({ date: '2024-01-09', amount: 77777, status: 'rejected' }),
  E({ date: null, amount: 55555 }),
]; };

test('only confirmed, dated entries are counted', () => {
  const k = C.kpis(fixture(), {});
  assert.equal(k.revenue, 80000);
  assert.equal(k.expenses, 18000);
  assert.equal(k.entryCount, 11);
});

test('unconfirmed are included only on request', () => {
  const k = C.kpis(fixture(), {}, { includeUnconfirmed: true });
  assert.equal(k.revenue, 80000 + 99999);
});

test('profit only from months with both income and expenses', () => {
  const k = C.kpis(fixture(), {});
  // Jan24: 30000-8000=22000, Feb24: 30000-4000=26000, Jan25: 15000-6000=9000; Mar24 partial
  assert.equal(k.actualMonths, 3);
  assert.equal(k.monthsTotal, 4);
  assert.equal(k.netProfitActual, 57000);
  assert.equal(k.revenueActualMonths, 75000);
  assert.ok(Math.abs(k.margin - 57000 / 75000 * 100) < 1e-9);
  assert.equal(k.avgMonthlyProfit, 19000);
  assert.equal(k.estProfit, 62000);
});

test('gross profit uses direct costs only (electricity default), salary excluded', () => {
  const k = C.kpis(fixture(), {});
  assert.equal(k.grossProfit, 75000 - (5000 + 4000 + 6000));
});

test('averages per day / week / month', () => {
  const k = C.kpis(fixture(), {});
  assert.equal(k.incDays, 7);
  assert.ok(Math.abs(k.avgDay - 80000 / 7) < 1e-9);
  assert.equal(k.monthsWithInc, 4);
  assert.equal(k.avgMonth, 20000);
  // weeks with income: 2024-W01 (Jan 5,6,7), W06 (Feb 10,11), W09 (Mar 1), 2025-W02 (Jan 10)
  assert.equal(k.weeksWithInc, 4);
  assert.equal(k.avgWeek, 20000);
});

test('visitors, average check, regulars share', () => {
  const k = C.kpis(fixture(), {});
  assert.equal(k.visitors, 65);
  // revenue on days with visitors: 10000+12000+8000+20000+10000+15000 = 75000 / 65
  assert.ok(Math.abs(k.avgCheck - 75000 / 65) < 1e-9);
  assert.ok(Math.abs(k.regularsShare - 10 / 22 * 100) < 1e-9);
});

test('missing values are null, never zero', () => {
  const k = C.kpis([], {});
  assert.equal(k.revenue, null);
  assert.equal(k.expenses, null);
  assert.equal(k.netProfitActual, null);
  assert.equal(k.avgCheck, null);
  assert.equal(k.margin, null);
  const only = C.kpis([E({ date: '2024-05-01', amount: 100 })], {});
  assert.equal(only.expenses, null);
  assert.equal(only.netProfitActual, null);
  assert.equal(only.visitors, null);
});

test('ISO weeks across year boundary', () => {
  assert.equal(C.isoWeek('2024-12-30'), '2025-W01');
  assert.equal(C.isoWeek('2026-01-01'), '2026-W01');
  assert.equal(C.isoWeek('2021-01-03'), '2020-W53');
  assert.equal(C.weekStart('2024-01-07'), '2024-01-01');
});

test('date validation rejects impossible dates', () => {
  assert.equal(C.validDate('2024-02-29'), true);
  assert.equal(C.validDate('2025-02-29'), false);
  assert.equal(C.validDate('2024-13-01'), false);
});

test('parseNum handles notebook formats', () => {
  assert.equal(C.parseNum('12 500'), 12500);
  assert.equal(C.parseNum('1 250,50'), 1250.5);
  assert.equal(C.parseNum(''), null);
  assert.equal(C.parseNum(null), null);
  assert.equal(C.parseNum('15000₸'), 15000);
});

test('extremes', () => {
  const s = C.series(fixture());
  const ex = C.extremes(s);
  assert.equal(ex.bestMonthProfit.key, '2024-02');
  assert.equal(ex.worstMonthProfit.key, '2025-01');
  assert.equal(ex.bestWeekRevenue.revenue, 30000);
  assert.equal(ex.worstWeekRevenue.revenue, 5000);
});

test('year comparison with % change', () => {
  const cmp = C.yearCompare(fixture(), {});
  const rev = cmp.rows.find((r) => r.key === 'revenue');
  assert.deepEqual(rev.values, [65000, 15000, null]);
  assert.ok(Math.abs(rev.changes[1] - (15000 - 65000) / 65000 * 100) < 1e-9);
  assert.equal(rev.changes[2], null);
});

test('arithmetic check against stated notebook total', () => {
  const es = [
    E({ id: 'a', date: '2024-06-01', amount: 1000 }),
    E({ id: 'b', date: '2024-06-01', amount: 2500 }),
    E({ id: 't', date: '2024-06-01', kind: 'total', totalScope: 'income', amount: 3500 }),
    E({ id: 'c', date: '2024-06-02', amount: 700 }),
    E({ id: 't2', date: '2024-06-02', kind: 'total', totalScope: 'income', amount: 1700 }),
  ];
  const ch = C.arithmeticChecks(es);
  assert.equal(ch.find((c) => c.id === 't').ok, true);
  const bad = ch.find((c) => c.id === 't2');
  assert.equal(bad.ok, false);
  assert.equal(bad.diff, 1000);
});

test('stated totals are not counted as revenue', () => {
  const k = C.kpis([E({ date: '2024-06-01', amount: 1000 }), E({ date: '2024-06-01', kind: 'total', amount: 1000 })], {});
  assert.equal(k.revenue, 1000);
});

test('duplicate page detection', () => {
  const base = [['2024-07-01', 100], ['2024-07-02', 200], ['2024-07-03', 300]];
  const es = [...base.map(([d, a]) => E({ date: d, amount: a, pageId: 'A' })), ...base.map(([d, a]) => E({ date: d, amount: a, pageId: 'B' }))];
  assert.equal(C.similarPages(es, 'A')[0].pageId, 'B');
  assert.equal(C.duplicateEntryHints(es).length, 3);
});

test('investment: payback = price / monthly net profit', () => {
  const es = fixture();
  const a = C.analyze(es, [], { purchasePrice: 1140000, extraInvest: 0, repairReservePct: 0 });
  assert.equal(a.inv.monthlyProfit, 19000);
  assert.equal(a.inv.paybackMonths, 60); // 1 140 000 / 19 000
  assert.ok(Math.abs(a.inv.roi - 19000 * 12 / 1140000 * 100) < 1e-9); // 20%
  assert.equal(a.inv.scenarios.realistic.paybackMonths, 60);
  assert.ok(a.inv.scenarios.pessimistic.monthly < a.inv.scenarios.realistic.monthly);
  assert.ok(a.inv.scenarios.optimistic.monthly > a.inv.scenarios.realistic.monthly);
});

test('investment with repair reserve and extra capex', () => {
  const a = C.analyze(fixture(), [], { purchasePrice: 1000000, extraInvest: 200000, repairReservePct: 5 });
  const rev = 75000 / 3;
  assert.ok(Math.abs(a.inv.reserve - rev * 0.05) < 1e-9);
  assert.ok(Math.abs(a.inv.adjMonthly - (19000 - rev * 0.05)) < 1e-9);
  assert.ok(Math.abs(a.inv.paybackAdjMonths - 1200000 / (19000 - rev * 0.05)) < 1e-9);
});

test('no profit data -> no payback, risk raised', () => {
  const a = C.analyze([E({ date: '2024-01-01', amount: 100 })], [], { purchasePrice: 1000 });
  assert.equal(a.inv.ok, false);
  assert.ok(a.risks.some((r) => r.title.includes('статьи расходов')));
});

test('page status derivation', () => {
  const es = [E({ pageId: 'x', status: 'confirmed', date: '2024-01-01', amount: 1 }), E({ pageId: 'x', status: 'review', date: '2024-01-01', amount: 2 })];
  assert.equal(C.pageStatus({ id: 'x', ocrAt: 1 }, es), 'review');
  es[1].status = 'rejected';
  assert.equal(C.pageStatus({ id: 'x', ocrAt: 1 }, es), 'confirmed');
  assert.equal(C.pageStatus({ id: 'y' }, es), 'uploaded');
});

test('break-even unknown (null, not 0) when no fixed costs recorded', () => {
  const a = C.analyze(fixture(), [], { variableCats: ['electricity', 'salary'] });
  assert.equal(a.inv.beRevenue, null);
  const b = C.analyze(fixture(), [], {});
  // fixed = salary 3000 / 3 months = 1000; variable = electricity 15000/3 = 5000 on revenue 25000 -> 1000/(1-0.2)
  assert.ok(Math.abs(b.inv.beRevenue - 1250) < 1e-9);
});

test('arithmetic check skips not_in_total entries and tolerates fractional-hour rounding', () => {
  const E = [
    { id: 'a', pageId: 'p', date: '2024-10-01', kind: 'income', category: 'visits', amount: 116666, status: 'recognized', flags: [] },
    { id: 'b', pageId: 'p', date: '2024-10-01', kind: 'income', category: 'visits', amount: 833, status: 'review', flags: ['not_in_total'] },
    { id: 't', pageId: 'p', date: '2024-10-01', kind: 'total', totalScope: 'income', amount: 116667, status: 'recognized', flags: [] },
  ];
  const c = C.arithmeticChecks(E)[0];
  assert.equal(c.computed, 116666);
  assert.equal(c.ok, true);
});
