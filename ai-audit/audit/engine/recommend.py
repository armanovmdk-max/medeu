"""Where profit can be recovered. Amounts are computed from records, never by a language model.

saving_kind
* confirmed: the money is already overpaid or lost according to documents of the period;
* forecast: the effect depends on an assumption that is written next to the number.
Costs of implementation are stated only when they are zero (organisational
measure); otherwise the owner has to estimate them.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import timedelta
from decimal import Decimal
from typing import Any

from audit.engine.detectors import D0, Detectors, by, ids, m, n1
from audit.engine.ledger import Row, month_key, months_between, short, total
from audit.engine.values import base_unit, norm_name, plural

F = dict[str, Any]


@dataclass
class Advice:
    rule: str
    title: str
    problem: str
    cause: str
    solution: str
    formula: str
    saving_kind: str = "forecast"
    saving_month: Decimal | None = None
    profit_month: Decimal | None = None
    once: Decimal | None = None
    days: int | None = None
    cost: Decimal | None = None
    priority: int = 2
    records: list[int] = field(default_factory=list)
    finding_ids: list[int] = field(default_factory=list)
    details: list[dict[str, Any]] = field(default_factory=list)


class Recommender:
    """`findings` are the saved cards of the audit: only the ones that passed the control are used."""

    def __init__(self, det: Detectors, findings: list[F]):
        self.det, self.led = det, det.led
        self.f = [x for x in findings if x.get("qc") != "failed" and x.get("decision") != "dismissed"]
        ds = self.led.days
        self.months = months_between(ds[0], ds[-1]) if ds else Decimal(1)

    @property
    def span(self) -> str:
        return short(self.months)

    def per_month(self, v: Decimal) -> Decimal:
        return (v / self.months).quantize(Decimal("0.01"))

    def _of(self, *rules: str) -> list[F]:
        return [x for x in self.f if x["rule"] in rules]

    @staticmethod
    def _sum(fs: list[F]) -> Decimal:
        return sum((x["amount"] for x in fs if x["amount"] is not None), D0)

    def run(self) -> list[Advice]:
        out = [*self._margin(), *self._suppliers(), *self._price_growth(), *self._writeoffs(), *self._shortage(), *self._overuse(),
               *self._shifts(), *self._stock_money(), *self._costs(), *self._discounts(), *self._returns(), *self._revenue_control(),
               *self._data()]
        rev = self.led.metrics()["revenue"].value
        big = rev / self.months * Decimal("0.01") if rev else D0
        for a in out:
            v = max(a.saving_month or D0, a.profit_month or D0, (a.once or D0) / 12)
            if v:
                a.priority = 1 if big and v >= big else 2 if big and v >= big / 4 else 3
        return sorted(out, key=lambda a: (a.priority, -max(a.saving_month or D0, a.profit_month or D0, (a.once or D0) / 12)))

    # ---------- menu ----------
    def _margin(self) -> list[Advice]:
        target = self.det.t("foodcost_pct") / 100
        stats = [d for d in self.det.dish_stats(self.led.sold_items()) if d["cost"] > d["revenue"] * target]
        if not stats:
            return []
        stats.sort(key=lambda d: -(d["cost"] - d["revenue"] * target))
        top, gain, det = stats[:10], D0, []
        for d in top:
            old = d["revenue"] / d["qty"]
            new = (d["cost"] / d["qty"] / target).quantize(Decimal(1))
            gain += (new - old) * d["qty"]
            det.append({"позиция": d["name"], "продано": float(d["qty"]), "цена сейчас": float(round(old, 2)), "цена при целевой себестоимости": float(new),
                        "себестоимость, %": float(round(d["share"], 1))})
        return [Advice(
            "PRF-01", f"Пересмотреть цены или рецептуру: {plural(len(top), 'позиция', 'позиции', 'позиций')} с низкой маржой",
            "Себестоимость выше целевой доли: " + ", ".join(f"{d['name']} ({d['share']:.0f}%)" for d in top[:5]) + ".",
            "Цена не пересчитана после роста закупки или завышен расход продуктов.",
            f"Поднять цену до расчётной или снизить расход, чтобы себестоимость была не выше {self.det.t('foodcost_pct')}%. Начать с позиций с наибольшим объёмом.",
            f"Σ (цена при целевой себестоимости − текущая) × продано ÷ {self.span} мес. = {m(self.per_month(gain))}. Допущение: объём продаж не изменится.",
            profit_month=self.per_month(gain), days=14, cost=D0, records=ids(*[d["rows"] for d in top], limit=300),
            finding_ids=[x["id"] for x in self._of("FDC-03")], details=det)]

    # ---------- purchases ----------
    def _suppliers(self) -> list[Advice]:
        rows = [r for r in self.led.primary("purchase") if r.item and r.counterparty and r.qty and r.qty > 0 and r.amount and r.date]
        extra, used, det = D0, [], []
        for (_, u), rs in by(rows, lambda r: (norm_name(r.item), base_unit(r.unit)[0])).items():
            diff, items, best_name, best_p = D0, [], "", None
            for month in by(rs, lambda r: month_key(r.date)).values():
                price = {}
                for s, x in by(month, lambda r: norm_name(r.counterparty)).items():
                    price[s] = total(x) / sum((r.qty * base_unit(r.unit)[1] for r in x), D0)
                if len(price) < 2:
                    continue
                best = min(price, key=lambda s: price[s])
                for r in month:
                    q = r.qty * base_unit(r.unit)[1]
                    if norm_name(r.counterparty) != best and r.amount > price[best] * q * Decimal("1.03"):
                        diff += r.amount - price[best] * q
                        items.append(r)
                        best_p, best_name = price[best], next(x.counterparty for x in month if norm_name(x.counterparty) == best)
            if items and diff > 0:
                extra += diff
                used += items
                det.append({"товар": items[0].item, "переплата": float(round(diff, 2)), "лучшая цена": float(round(best_p, 2)), "ед.": u or "", "лучший поставщик": best_name})
        if not extra:
            return []
        det.sort(key=lambda d: -d["переплата"])
        return [Advice(
            "PRF-02", f"Покупать у поставщика с лучшей ценой: {plural(len(det), 'товар', 'товара', 'товаров')}",
            "Один и тот же товар в одном месяце покупали по разной цене: " + ", ".join(f"{d['товар']} — у «{d['лучший поставщик']}» дешевле" for d in det[:4]) + ".",
            "Нет сравнения цен перед заказом.", "Закрепить основного поставщика по каждому товару и сверять цены раз в месяц. Перед переходом проверить качество.",
            f"Σ (сумма закупки − количество × лучшая цена того же месяца) = {m(extra.quantize(Decimal('0.01')))} за период ÷ {self.span} мес. = {m(self.per_month(extra))}",
            "confirmed", self.per_month(extra), days=14, cost=D0, records=ids(used), details=det[:30])]

    def _price_growth(self) -> list[Advice]:
        fs = self._of("PUR-02")
        if not fs:
            return []
        s = self._sum(fs)
        return [Advice(
            "PRF-03", f"Договориться о ценах: {plural(len(fs), 'подорожавший товар', 'подорожавших товара', 'подорожавших товаров')}", "; ".join(x["title"] for x in fs[:3]) + ".", "Цены выросли без согласования или пересмотра договора.",
            "Запросить обоснование роста, получить предложения ещё двух поставщиков, зафиксировать цену в договоре на квартал.",
            f"Σ переплаты к начальной цене {m(s)} ÷ {self.span} мес. = {m(self.per_month(s))}. Верхняя граница: если цена вернётся к начальной.",
            saving_month=self.per_month(s), days=30, cost=D0, records=[i for x in fs for i in x["records"]][:300], finding_ids=[x["id"] for x in fs])]

    # ---------- stock ----------
    def _writeoffs(self) -> list[Advice]:
        out = []
        for x in self._of("STK-03"):
            norm = Decimal(str((x.get("extra") or {}).get("norm") or 0))
            over = x["amount"] - norm
            out.append(Advice(
                "PRF-04", "Снизить списания до нормы", x["problem"], "Заказ больше потребности, нарушение сроков или условий хранения.",
                "Заказывать по фактическому расходу, ввести ротацию «первым пришёл — первым ушёл», каждую порчу оформлять актом с фото и причиной.",
                f"({m(x['amount'])} − {m(norm.quantize(Decimal('0.01')))}) ÷ {self.span} мес. = {m(self.per_month(over))}", "confirmed", self.per_month(over), days=30, cost=D0,
                records=x["records"][:300], finding_ids=[x["id"]]))
        return out

    def _shortage(self) -> list[Advice]:
        fs = self._of("STK-01")
        # products with a proven overuse are handled by PRF-06: the same money is not promised twice
        known = {norm_name((x.get("extra") or {}).get("item")) for x in self._of("FDC-01")}
        items = [d for x in fs for d in x.get("details") or [] if norm_name(d["товар"]) not in known]
        s = sum((Decimal(str(d["сумма"])) for d in items), D0)
        if not s:
            return []
        return [Advice(
            "PRF-05", "Прекратить недостачи на складе", "Не хватает: " + ", ".join(f"{d['товар']} — {m(d['сумма'])}" for d in items[:4]) + ".", "Нет ежедневного контроля дорогих позиций и материальной ответственности.",
            "Ежедневно пересчитывать 10 самых дорогих позиций, раз в неделю сверять с учётом, оформить материальную ответственность.",
            f"{m(s)} ÷ {self.span} мес. = {m(self.per_month(s))}" + (" (без продуктов с перерасходом: они в отдельной рекомендации)" if known else "")
            + ". Верхняя граница: если недостачи прекратятся полностью.",
            saving_month=self.per_month(s), days=14, cost=D0, records=[i for x in fs for i in x["records"]][:300], finding_ids=[x["id"] for x in fs])]

    def _overuse(self) -> list[Advice]:
        fs = self._of("FDC-01")
        if not fs:
            return []
        s = self._sum(fs)
        return [Advice(
            "PRF-06", "Привести расход продуктов к нормам", "; ".join(x["title"] for x in fs[:4]) + ".", "Порции больше нормы, заготовки не учитываются или техкарты устарели.",
            "Сделать контрольные проработки, поставить весы на раздаче, обновить техкарты, учитывать полуфабрикаты в инвентаризации.",
            f"Σ перерасхода {m(s)} ÷ {self.span} мес. = {m(self.per_month(s))}. Верхняя граница: если расход вернётся к норме.",
            saving_month=self.per_month(s), days=30, records=[i for x in fs for i in x["records"]][:300], finding_ids=[x["id"] for x in fs])]

    def _stock_money(self) -> list[Advice]:
        fact = [r for r in self.led.of("stock_fact") if r.item and r.qty and r.date]
        ds = self.led.days
        if not fact or not ds:
            return []
        last = max(r.date for r in fact)
        prices, limit = self.det.led.avg_price(), self.det.t("stock_days")
        start = max(ds[0], last - timedelta(days=60))
        span = (last - start).days + 1
        if span < 14:
            return []
        used: dict[str, Decimal] = defaultdict(lambda: D0)
        sold = [r for r in self.led.sold_items() if not r.whole or r.date.replace(day=1) >= start]
        for r in sold + self.led.primary("writeoff"):
            if r.item and r.qty and start <= r.date <= last:
                used[norm_name(r.item)] += r.qty * base_unit(r.unit)[1]
        rec = self.det.recipes()
        for s in sold:
            for r in rec.get(norm_name(s.item), []) if s.item and s.qty and start <= s.date <= last else []:
                if r.qty:
                    used[norm_name(r.item)] += s.qty * r.qty * base_unit(r.unit)[1]
        if not used:
            return []
        frozen, det, rs = D0, [], []
        for r in (x for x in fact if x.date == last):
            u, k = base_unit(r.unit)
            p = r.price / k if r.price else prices.get((norm_name(r.item), u))
            if not p:
                continue
            q, per_day = r.qty * k, used[norm_name(r.item)] / span
            over = q - per_day * limit
            if over > 0 and over * p > self.det.t("cash_tolerance"):
                frozen += over * p
                rs.append(r)
                det.append({"товар": r.item, "остаток": float(r.qty), "ед.": r.unit or "", "хватит на дней": float(round(q / per_day, 0)) if per_day else None, "лишнее на сумму": float(round(over * p, 2))})
        if not rs:
            return []
        det.sort(key=lambda d: -d["лишнее на сумму"])
        dead = [d["товар"] for d in det if d["хватит на дней"] is None]
        return [Advice(
            "PRF-07", f"Высвободить деньги из лишних запасов: {plural(len(rs), 'позиция', 'позиции', 'позиций')}", f"Запас больше чем на {limit} дней." + (f" Не расходовались за {span} дней: " + ", ".join(dead[:5]) + "." if dead else ""),
            "Закупка не привязана к продажам.", "Остановить закупку этих позиций, распродать или вернуть поставщику то, что не движется.",
            f"Σ (остаток − средний расход в день × {limit}) × цена = {m(frozen.quantize(Decimal('0.01')))}. Эффект разовый: деньги вернутся в оборот, это не прибыль.",
            once=frozen.quantize(Decimal("0.01")), days=45, cost=D0, records=ids(rs), details=det[:30])]

    # ---------- people ----------
    def _shifts(self) -> list[Advice]:
        sh, pay, sales = self.led.of("shift"), self.led.primary("payroll"), [r for r in self.led.primary("sale") if not r.whole]
        sh = [s for s in sh if s.employee and s.date]
        if len(sh) < 20 or not pay or not sales:
            return []
        staff, rev = by(sh, lambda r: r.date), by(sales, lambda r: r.date)
        days = [d for d in staff if d in rev]
        n: dict[int, list] = defaultdict(list)
        for d in days:
            n[d.weekday()].append(d)
        if len(days) < 21 or len(n) < 5:
            return []
        per_person = {w: sum((total(rev[d]) for d in x), D0) / sum(len(staff[d]) for d in x) for w, x in n.items()}
        avg = sum((total(rev[d]) for d in days), D0) / sum(len(staff[d]) for d in days)
        cost = total(pay) / len(sh)
        names = ("понедельник", "вторник", "среда", "четверг", "пятница", "суббота", "воскресенье")
        det, save, rs = [], D0, []
        for w, x in n.items():
            people = sum(len(staff[d]) for d in x)
            need = sum((total(rev[d]) for d in x), D0) / avg
            if per_person[w] < avg * Decimal("0.7") and people / len(x) >= 2 and people - need >= len(x) * Decimal("0.5"):
                cut = (people - need).quantize(Decimal("0.1"))
                save += cut * cost
                rs += [s for d in x for s in staff[d]]
                det.append({"день": names[w], "людей в смене": round(people / len(x), 1), "выручка на человека": float(round(per_person[w], 0)),
                            "в среднем по неделе": float(round(avg, 0)), "лишних смен за период": float(cut)})
        if not det:
            return []
        return [Advice(
            "PRF-08", "Сократить смены в слабые дни: " + ", ".join(d["день"] for d in det), "Выручка на человека в эти дни ниже средней на 30% и больше.", "Одинаковый график в сильные и слабые дни.",
            "Составить график по загрузке: меньше людей в слабые дни, перенести уборку, заготовку и обучение на эти часы.",
            f"лишние смены × средняя стоимость смены {m(cost.quantize(Decimal('0.01')))} ÷ {self.span} мес. = {m(self.per_month(save))}. Допущение: оплата зависит от числа смен.",
            saving_month=self.per_month(save), days=14, cost=D0, records=ids(rs, limit=300), details=det)]

    # ---------- costs and control ----------
    def _costs(self) -> list[Advice]:
        fs = [x for x in self._of("FIN-02") if (x.get("extra") or {}).get("category") not in ("taxes", "loan")]
        return [Advice(
            "PRF-09", "Вернуть расход к прежнему уровню: " + x["title"].split(":")[0], x["problem"], "Причина роста пока неизвестна: нужны счета и тарифы.",
            "Сравнить счета двух месяцев по строкам, проверить тариф и показания счётчиков, отказаться от лишних услуг.",
            f"{x['formula']}. Верхняя граница: если расход вернётся к среднему.", saving_month=x["amount"], days=30, records=x["records"][:200], finding_ids=[x["id"]])
            for x in sorted(fs, key=lambda x: -(x["amount"] or 0))[:4]]

    def _discounts(self) -> list[Advice]:
        d, s = total(self.led.primary("discount")), total(self.led.primary("sale"))
        lim = self.det.t("discount_share_pct") / 100
        if not d or not s or d <= s * lim:
            return []
        over = d - s * lim
        return [Advice(
            "PRF-10", "Ограничить скидки", f"Скидки {n1(d / s * 100)}% от выручки при пороге {m(self.det.t('discount_share_pct'))}%.", "Скидки даются без лимита и основания.",
            "Ввести лимит скидки для сотрудника, скидки сверх лимита — только с паролем руководителя.",
            f"({m(d)} − {m(s)} × {m(self.det.t('discount_share_pct'))}%) ÷ {self.span} мес. = {m(self.per_month(over))}. Допущение: гости не уйдут из-за меньшей скидки.",
            profit_month=self.per_month(over), days=7, cost=D0, records=ids(self.led.primary("discount"), limit=300), finding_ids=[x["id"] for x in self._of("CSH-08", "CSH-09")])]

    def _returns(self) -> list[Advice]:
        out = []
        dup = self._of("PUR-01", "PUR-03", "PUR-04", "PUR-06")
        if dup:
            conf = all(x["decision"] == "confirmed" for x in dup)
            out.append(Advice(
                "PRF-11", "Вернуть переплату поставщикам", "; ".join(x["title"] for x in dup[:3]) + ".", "Накладные оплачиваются без сверки с заказом и приёмкой.",
                "Провести акты сверки, получить возврат или зачёт. Дальше оплачивать только накладные, совпавшие с заказом и приёмкой.",
                f"Σ по {len(dup)} карточкам = {m(self._sum(dup))}. Эффект разовый" + ("." if conf else " и предварительный: сначала подтвердите карточки."),
                "confirmed" if conf else "forecast", once=self._sum(dup), days=14, cost=D0, records=[i for x in dup for i in x["records"]][:300], finding_ids=[x["id"] for x in dup]))
        debts = [x for x in self._of("ACC-04") if (x.get("extra") or {}).get("kind") == "receivable"]
        if debts:
            out.append(Advice(
                "PRF-12", "Собрать просроченные долги", debts[0]["problem"], "Нет графика напоминаний и лимита отсрочки.", "Обзвонить должников, подписать графики погашения, ввести лимит долга на клиента.",
                f"Σ просроченных долгов = {m(self._sum(debts))}. Эффект разовый: деньги вернутся в оборот.", once=self._sum(debts), days=30, cost=D0,
                records=debts[0]["records"], finding_ids=[x["id"] for x in debts]))
        return out

    def _revenue_control(self) -> list[Advice]:
        fs = self._of("FRD-01", "CSH-01", "CSH-02", "ACC-02")
        fs = [x for x in fs if x["rule"] in ("FRD-01", "ACC-02") or (x.get("extra") or {}).get("short")]
        if not fs:
            return []
        s = self._sum(fs)
        return [Advice(
            "PRF-13", "Ввести ежедневную сверку выручки", f"Расхождений по выручке и кассе: {len(fs)}.", "Касса, журнал и банк не сверяются в день операции.",
            "Каждый вечер сверять Z-отчёт, журнал, наличные и терминал двумя людьми. Расхождение объяснять в тот же день.",
            f"Σ расхождений {m(s)} ÷ {self.span} мес. = {m(self.per_month(s))}. Верхняя граница: часть расхождений может объясниться при проверке.",
            saving_month=self.per_month(s), days=7, cost=D0, records=[i for x in fs for i in x["records"]][:300], finding_ids=[x["id"] for x in fs])]

    def _data(self) -> list[Advice]:
        """Businesses with a paper notebook only: what to start recording first."""
        need = []
        for kind, text in (("expense", "расходы с чеками"), ("purchase", "накладные поставщиков"), ("stock_fact", "инвентаризацию раз в месяц"), ("cash_close", "остаток кассы на конец дня"),
                           ("payroll", "выплаты сотрудникам")):
            if not self.led.of(kind):
                need.append(text)
        if not need:
            return []
        rows: list[Row] = []
        return [Advice(
            "PRF-14", "Начать записывать недостающие данные", "Нет данных: " + ", ".join(need) + ".", "Без них часть потерь не видна и прибыль нельзя посчитать точно.",
            "Вести эти записи ежедневно: достаточно тетради или таблицы. Загружать фото или файл раз в неделю.", "Сумма не рассчитывается: данных для оценки нет.",
            days=7, cost=D0, records=ids(rows), priority=2)]
