"""The audit report: 19 sections built from the database.

Numbers come from the engine. Text written by Claude is placed into separate
fields and is always labelled. Each finding refers to documents, pages, rows.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select

from audit.agents import cards
from audit.agents.registry import AGENTS
from audit.db.models import AgentTask, ApiCall, Audit, Business, Document, Recommendation, Record, RecordChange, utcnow
from audit.db.session import session_scope
from audit.engine import taxonomy as tx
from audit.engine.detectors import m
from audit.engine.ledger import Ledger, month_name, short
from audit.engine.values import plural

STATUS = {"actual": "по данным", "partial": "неполные данные", "estimate": "оценка", "none": "нет данных"}
DOC_STATUS = {"uploaded": "загружен", "queued": "в очереди", "processing": "обрабатывается", "done": "обработан", "review": "требует проверки", "waiting_ai": "ждёт Claude", "error": "ошибка", "rejected": "отклонён"}
EVIDENCE_LIMIT = 12


def money(v: Decimal | None, cur: str) -> str:
    return "нет данных" if v is None else f"{m(v)} {cur}"


def _d(v: date | None) -> str:
    return f"{v:%d.%m.%Y}" if v else "—"


def table(columns: list[str], rows: list[list[Any]], refs: list[Any] | None = None) -> dict[str, Any]:
    """refs: one link per row, e.g. {"finding": 5} or {"document": 3}."""
    return {"columns": columns, "rows": rows, "refs": refs or []}


def build(audit_id: int, led: Ledger) -> dict[str, Any]:
    fs = cards.load(audit_id)
    live = [f for f in fs if f["qc"] != "failed" and f["decision"] != "dismissed"]
    gone = [f for f in fs if f not in live]
    mt, cov = led.metrics(), led.coverage()
    with session_scope() as db:
        a = db.get(Audit, audit_id)
        b = db.get(Business, a.business_id)
        cur = b.currency
        docs = [{"id": d.id, "name": d.name, "type": tx.DOC_TYPES.get(d.doc_type, d.doc_type), "source": tx.SOURCES.get(d.source, d.source), "status": d.status, "from": d.period_from, "to": d.period_to,
                 "records": d.record_count, "sha256": d.sha256, "problems": d.problems, "error": d.error, "demo": d.demo}
                for d in db.scalars(select(Document).where(Document.business_id == b.id, Document.status != "rejected").order_by(Document.id))]
        tasks = {t.key: {"agent": t.agent, "status": t.status, "error": t.error, "result": t.result or {}, "title": t.title} for t in db.scalars(select(AgentTask).where(AgentTask.audit_id == audit_id))}
        recs = [{"id": r.id, "rule": r.rule, "title": r.title, "problem": r.problem, "cause": r.cause, "solution": r.solution, "saving_kind": r.saving_kind, "saving_month": r.saving_month,
                 "profit_month": r.profit_month, "once": r.once, "formula": r.formula, "days": r.days, "cost": r.cost, "payback": payback(r), "priority": r.priority, "documents": r.documents,
                 "finding_ids": r.finding_ids, "ai_comment": r.ai_comment}
                for r in db.scalars(select(Recommendation).where(Recommendation.audit_id == audit_id).order_by(Recommendation.priority, Recommendation.id))]
        waiting = dict(db.execute(select(Record.document_id, func.count()).where(Record.business_id == b.id, Record.status.in_(("review", "recognized"))).group_by(Record.document_id)).all())
        manual = db.scalar(select(func.count()).select_from(Record).where(Record.business_id == b.id, Record.manual.is_(True), Record.status != "rejected"))
        edits = db.scalar(select(func.count()).select_from(RecordChange).join(Record, Record.id == RecordChange.record_id).where(Record.business_id == b.id))
        head = {"audit_id": a.id, "title": a.title, "business": b.name, "kind": tx.BUSINESS_KINDS.get(b.kind, b.kind), "currency": cur, "demo": b.demo, "about": (b.profile or {}).get("about", ""),
                "period_from": a.period_from or cov["from"], "period_to": a.period_to or cov["to"], "created_at": utcnow(), "preliminary": True, "include_unconfirmed": a.include_unconfirmed,
                "branches": a.branches, "sources": [tx.SOURCES.get(s, s) for s in a.sources or []]}
    limits = _limits(led, tasks, docs, waiting, head)

    def metric(*keys: str) -> dict[str, Any]:
        rows = [[x.label, f"{float(x.value):.1f}%".replace(".", ",") if x.unit == "pct" and x.value is not None else m(x.value) if x.unit == "int" else money(x.value, cur), STATUS[x.status], x.formula,
                 str(len(x.rows))] for k in keys if (x := mt.get(k))]
        return table(["Показатель", "Значение", "Точность", "Как посчитано", "Записей"], rows, [{"metric": k} for k in keys if k in mt])

    def notes(*keys: str) -> list[str]:
        return list(dict.fromkeys(w for k in keys if k in mt for w in mt[k].warnings))

    def cards_table(items: list[dict[str, Any]]) -> dict[str, Any]:
        items = sorted(items, key=lambda f: ({"high": 0, "mid": 1, "low": 2}[f["risk"]], -(f["amount"] or 0)))
        return table(["Карточка", "Дата", "Что найдено", "Сумма", "Расчёт", "Риск", "Категория", "Контроль"], [
            [f["number"], _d(f["date"]), f["title"], money(f["amount"], cur) if f["amount"] is not None else "не рассчитывается", f["formula"], cards.RISKS[f["risk"]], cards.CATEGORIES[f["category"]], cards.QC[f["qc"]]] for f in items],
            [{"finding": f["id"]} for f in items])

    def by_agent(*agents: str) -> list[dict[str, Any]]:
        return [f for f in live if f["agent"] in agents]

    def section(title: str, text: list[str] | None = None, tables: list[dict[str, Any]] | None = None, *agents: str) -> dict[str, Any]:
        ai = [{"agent": AGENTS[x].title, "text": t["result"]["ai_summary"]} for x in agents if (t := tasks.get(x)) and t["result"].get("ai_summary")]
        return {"title": title, "text": [x for x in text or [] if x], "tables": [t for t in tables or [] if t["rows"]], "ai": ai}

    tot = cards.totals(live)
    months = led.monthly()
    plan = plans(live, recs, docs, cov, waiting)
    save = sum((r["saving_month"] for r in recs if r["saving_month"] and r["saving_kind"] == "confirmed"), Decimal(0))
    fore = sum((v for r in recs if r["saving_kind"] == "forecast" for v in (r["saving_month"], r["profit_month"]) if v), Decimal(0))
    cat_rows = led.breakdown("costs", "category", 20)
    sup = led.breakdown("purchase", "counterparty", 10)
    staff = led.breakdown("payroll", "employee", 20)
    recs_table = table(["Код", "Рекомендация", "Эффект", "Вид", "Срок", "Стоимость внедрения", "Окупаемость", "Приоритет"], [
        [r["rule"], r["title"], effect(r, cur), "по документам" if r["saving_kind"] == "confirmed" else "прогноз", f"{r['days']} дн." if r["days"] else "—", cost_text(r["cost"], cur), r["payback"], str(r["priority"])]
        for r in recs], [{"recommendation": r["id"]} for r in recs])
    chief = tasks.get("plan", {}).get("result", {})
    sections = [
        section("Характеристика бизнеса", [f"{head['business']}. Вид деятельности: {head['kind'].lower()}. Валюта: {cur}.", head["about"]]),
        section("Проверенный период", [f"{_d(head['period_from'])} — {_d(head['period_to'])}, календарных дней: {cov['calendar_days']}, дней с продажами: {cov['sale_days']}.",
                                       "Филиалы: " + ", ".join(head["branches"]) + "." if head["branches"] else ""]),
        section("Подключённые источники", [f"Документов: {len(docs)}. Оригиналы сохранены без изменений, контрольные суммы — в приложении."], [table(
            ["Документ", "Тип", "Источник", "Период", "Записей", "Состояние"], [[d["name"], d["type"], d["source"], f"{_d(d['from'])} — {_d(d['to'])}", str(d["records"]), DOC_STATUS.get(d["status"], d["status"])] for d in docs],
            [{"document": d["id"]} for d in docs])]),
        section("Полнота данных", [*limits, f"Записей, внесённых вручную: {manual}. Исправлений распознанных записей: {edits}." if manual or edits else ""],
                [table(["Вид данных", "Записей", "Период", "Источники"], [[tx.label(k), str(v["records"]), f"{_d(v['from'])} — {_d(v['to'])}", ", ".join(tx.SOURCES.get(s, s) for s in v["sources"])] for k, v in cov["kinds"].items()])], "ocr"),
        section("Выручка", notes("revenue"), [metric("revenue", "refunds", "discounts", "voids", "guests", "avg_check"), table(["Месяц", "Выручка"], [[month_name(x["key"]), money(x["revenue"], cur)] for x in months]),
                                               cards_table(by_agent("sales"))], "sales"),
        section("Расходы", notes("opex"), [metric("opex", "fixed", "variable", "rent", "utilities"), table(["Статья", "Сумма", "Записей"], [[x["name"], money(Decimal(str(x["value"])), cur), str(x["records"])] for x in cat_rows])]),
        section("Расчётная прибыль", notes("net_profit", "gross_profit"), [metric("gross_profit", "net_profit", "margin", "cash_flow"), table(
            ["Месяц", "Выручка", "Себестоимость", "Расходы", "Прибыль"], [[month_name(x["key"]), money(x["revenue"], cur), money(x["cogs"], cur), money(x["opex"], cur), money(x["profit"], cur) if x["complete"] else "не считается: неполный месяц"]
                                                                          for x in months]), cards_table(by_agent("finance"))], "finance"),
        section("Себестоимость", notes("cogs"), [metric("cogs"), cards_table(by_agent("foodcost"))], "foodcost"),
        section("Складские расхождения", [], [metric("writeoffs"), cards_table(by_agent("stock"))], "stock"),
        section("Кассовые расхождения", [], [cards_table(by_agent("cash"))], "cash"),
        section("Закупки и поставщики", [], [metric("purchases"), table(["Поставщик", "Закупки", "Строк"], [[x["name"], money(Decimal(str(x["value"])), cur), str(x["records"])] for x in sup]), cards_table(by_agent("purchase"))], "purchase"),
        section("Расходы на сотрудников", [], [metric("payroll"), table(["Сотрудник", "Выплачено", "Выплат"], [[x["name"], money(Decimal(str(x["value"])), cur), str(x["records"])] for x in staff]), cards_table(by_agent("hr"))], "hr"),
        section("Подтверждённые потери", [f"Сумма без повторного счёта: {money(tot['confirmed_loss']['amount'], cur)}." if tot["confirmed_loss"]["count"] else "Подтверждённых документами потерь не найдено.",
                                          f"Возможные расхождения сверх этого: расчётные отклонения {money(tot['deviation']['amount'], cur)}, операции для проверки {money(tot['suspicious']['amount'], cur)}. Это не потери, пока причина не установлена."],
                [cards_table([f for f in live if f["category"] == "confirmed_loss"])]),
        section("Операции, требующие проверки", ["Карточки ниже — повод для проверки, а не доказательство нарушения."], [cards_table([f for f in live if f["category"] == "suspicious"])], "fraud", "accounting"),
        section("Документы, требующие проверки", [] if any(d["status"] in ("review", "waiting_ai", "error") for d in docs) else ["Таких документов нет."], [table(
            ["Документ", "Состояние", "Строк ждут подтверждения", "Причина"], [[d["name"], DOC_STATUS.get(d["status"], d["status"]), str(waiting.get(d["id"], 0)), d["error"] or "; ".join(d["problems"][:3]) or "—"]
                                                                            for d in docs if d["status"] in ("review", "waiting_ai", "error") or waiting.get(d["id"])],
            [{"document": d["id"]} for d in docs if d["status"] in ("review", "waiting_ai", "error") or waiting.get(d["id"])])]),
        section("Возможности увеличения прибыли", [f"Экономия по документам периода: {money(save, cur)} в месяц. Прогноз при выполнении допущений: до {money(fore, cur)} в месяц. Суммы разных рекомендаций могут пересекаться." if recs else "Данных для расчёта не хватает."],
                [recs_table], "profit"),
        section("Рекомендации на 7 дней", [], [steps_table(plan["days_7"])]),
        section("План на 30 дней", [], [steps_table(plan["days_30"])]),
        section("План на 90 дней", [], [steps_table(plan["days_90"])]),
    ]
    if chief.get("business"):
        sections[0]["ai"].append({"agent": AGENTS["chief"].title, "text": chief["business"]})
    for n, s in enumerate(sections, 1):
        s["n"] = n
        if not s["text"] and not s["tables"] and not s["ai"]:
            s["text"] = ["Отклонений нет или данных для проверки не хватает: см. раздел 4."]
    evidence = []
    for f in live:
        ev = cards.evidence(f["records"], EVIDENCE_LIMIT)
        evidence.append({"finding": f["id"], "number": f["number"], "title": f["title"], "category": cards.CATEGORIES[f["category"]], "origin": f["origin"], "problem": f["problem"], "formula": f["formula"],
                         "amount": f["amount"], "confidence": f["confidence"], "alternatives": f["alternatives"], "checks": f["checks"], "ai_comment": f["ai_comment"], "qc_note": f["qc_note"], "overlaps": f["overlaps"],
                         "total_records": f["record_count"], "records": [{"id": e["id"], "document": e["document"], "document_id": e["document_id"], "page": e["page"], "row": e["row"], "date": e["date"], "amount": e["amount"],
                                                                           "what": e["item"] or e["counterparty"] or e["employee"] or (e["text"] or "")[:60] or tx.label(e["kind"])} for e in ev]})
    data = {"head": head, "totals": {k: tot[k] for k in ("confirmed_loss", "deviation", "suspicious")}, "saving": {"confirmed": save, "forecast": fore}, "summary": auto_summary(mt, tot, cur, recs), "summary_by": "engine",
            "sections": sections, "recommendations": recs, "plan": plan, "limits": limits, "evidence": evidence, "withdrawn": [{"number": f["number"], "title": f["title"], "why": f["decision_note"] or f["qc_note"]} for f in gone],
            "documents": [{"id": d["id"], "name": d["name"], "sha256": d["sha256"]} for d in docs], "agents": [{"name": AGENTS[t["agent"]].name, "title": t["title"], "status": t["status"], "summary": t["result"].get("summary", ""),
                                                                                                                  "ai": (t["result"].get("ai") or {}).get("status", "")} for t in tasks.values()]}
    return plain(data)


def payback(r: Recommendation) -> str:
    gain = (r.saving_month or 0) + (r.profit_month or 0)
    if r.cost is None:
        return "после оценки затрат"
    if r.cost == 0:
        return "сразу"
    return f"{short(r.cost / gain)} мес." if gain else "—"


def cost_text(v: Decimal | None, cur: str) -> str:
    return "нужна оценка" if v is None else "без вложений" if v == 0 else money(v, cur)


def effect(r: dict[str, Any], cur: str) -> str:
    parts = []
    if r["saving_month"]:
        parts.append(f"экономия {money(r['saving_month'], cur)} в месяц")
    if r["profit_month"]:
        parts.append(f"прибыль +{money(r['profit_month'], cur)} в месяц")
    if r["once"]:
        parts.append(f"разово {money(r['once'], cur)}")
    return "; ".join(parts) or "не рассчитывается"


def _limits(led: Ledger, tasks: dict, docs: list[dict], waiting: dict, head: dict) -> list[str]:
    cov = led.coverage()
    out = []
    if head["demo"]:
        out.append("Все данные этого отчёта — DEMO: предприятие и цифры вымышлены.")
    if cov["missing"]:
        out.append("Нет данных: " + ", ".join(tx.label(k).lower() for k in cov["missing"]) + ". Связанные проверки не выполнены.")
    if cov["excluded_unconfirmed"]:
        out.append(f"Не вошли в расчёт неподтверждённые записи: {cov['excluded_unconfirmed']}.")
    if head["include_unconfirmed"]:
        out.append("В расчёт включены неподтверждённые записи. Выводы по ним предварительные.")
    unread = [d["name"] for d in docs if d["status"] in ("error", "waiting_ai", "queued", "processing")]
    if unread:
        out.append(f"Не прочитаны документы ({len(unread)}): " + ", ".join(f"«{n}»" for n in unread[:6]) + ("…" if len(unread) > 6 else "") + ".")
    same = {(o["document_id"], o["same_as"]) for o in led.overlaps if o["same_as"]}
    months: dict[str, set[str]] = {}
    for o in led.overlaps:
        if not o["same_as"]:
            months.setdefault(tx.KINDS[o["kind"]].lower(), set()).add(o["period"])
    out += [f"Суммы за месяц целиком не сложены с подробными записями ({k}): " + ", ".join(month_name(x) for x in sorted(v)) + "." for k, v in months.items()]
    if same:
        out.append(f"Повторяющиеся выгрузки не посчитаны дважды: {plural(len(same), 'пара документов', 'пары документов', 'пар документов')}.")
    for t in tasks.values():
        out += t["result"].get("limits", [])
        if t["status"] in ("error", "stopped"):
            out.append(f"Не выполнено: {t['title']}" + (f" ({t['error'][:150]})" if t["error"] else "") + ".")
    off = {(t["result"].get("ai") or {}).get("reason") for t in tasks.values() if (t["result"].get("ai") or {}).get("status") in ("off", "error")} - {None, ""}
    out += [f"Без анализа Claude (только расчёты программы): {r}" for r in sorted(off)]
    bad = sum(len((t["result"].get("ai") or {}).get("unverified") or []) for t in tasks.values())
    if bad:
        out.append(f"В текстах Claude есть числа, которых нет в данных: {bad}. Они отмечены в карточках задач, в расчётах не используются.")
    return list(dict.fromkeys(out))


def auto_summary(mt: dict, tot: dict, cur: str, recs: list[dict]) -> str:
    rev, net = mt["revenue"], mt["net_profit"]
    s = [f"Выручка: {money(rev.value, cur)} ({STATUS[rev.status]}).", f"Расчётная прибыль: {money(net.value, cur)} ({STATUS[net.status]})."]
    if tot["confirmed_loss"]["count"]:
        s.append(f"Подтверждённые потери: {money(tot['confirmed_loss']['amount'], cur)}.")
    if tot["suspicious"]["count"] or tot["deviation"]["count"]:
        s.append(f"Нужно проверить: {plural(tot['suspicious']['count'] + tot['deviation']['count'], 'карточку', 'карточки', 'карточек')}.")
    if recs:
        s.append(f"Начать с рекомендации «{recs[0]['title']}».")
    return " ".join(s)


def plans(live: list[dict], recs: list[dict], docs: list[dict], cov: dict, waiting: dict) -> dict[str, list[dict[str, Any]]]:
    """Plan without a language model: urgent checks first, then recommendations by term."""
    d7, d30, d90 = [], [], []
    for f in sorted((f for f in live if f["risk"] == "high" and f["qc"] != "failed"), key=lambda f: -(f["amount"] or 0))[:6]:
        if f["checks"]:
            d7.append({"action": f["checks"][0], "why": f["title"], "refs": [f["number"]]})
    if n := sum(waiting.values()):
        d7.append({"action": f"Подтвердить или исправить распознанные записи: {n}", "why": "Пока они не подтверждены, в расчёт не входят", "refs": []})
    for r in recs:
        step = {"action": r["solution"], "why": r["title"], "refs": [r["rule"]]}
        (d7 if (r["days"] or 30) <= 7 else d30 if (r["days"] or 30) <= 30 else d90).append(step)
    if cov["missing"]:
        d30.append({"action": "Начать вести и загружать: " + ", ".join(tx.label(k).lower() for k in cov["missing"][:6]), "why": "Без этих данных часть проверок невозможна", "refs": []})
    d90 += [{"action": "Повторить аудит и сравнить показатели", "why": "Проверить, что потери сократились, а рекомендации дали расчётный эффект", "refs": []},
            {"action": "Закрепить ежемесячную сверку кассы, склада, поставщиков и банка", "why": "Расхождения дешевле исправлять в том же месяце", "refs": []}]
    return {"days_7": d7, "days_30": d30, "days_90": d90}


def steps_table(steps: list[dict[str, Any]]) -> dict[str, Any]:
    return table(["Действие", "Зачем", "Основание"], [[s["action"], s["why"], ", ".join(s["refs"]) or "—"] for s in steps])


def apply_ai(data: dict[str, Any], ans: dict[str, Any]) -> None:
    """Claude rewrites the summary and the plan. Steps without a valid reference are dropped."""
    known = {e["number"] for e in data["evidence"]} | {r["rule"] for r in data["recommendations"]}
    data["summary_engine"], data["summary"], data["summary_by"] = data["summary"], ans["main"], "claude"
    for i, k in enumerate(("days_7", "days_30", "days_90")):
        steps = [{**s, "refs": [r for r in s["refs"] if r in known]} for s in ans[k]]
        steps = [s for s in steps if s["refs"] and not cards.accuses(s["action"], s["why"])]
        if steps:
            data["plan"][k] = steps
            sec = data["sections"][16 + i]
            sec["tables"] = [steps_table(steps)]
            sec["text"] = ["План составлен Claude по карточкам и рекомендациям."]


def ai_usage(audit_id: int) -> dict[str, Any]:
    with session_scope() as db:
        n, tin, tout, cost = db.execute(select(func.count(), func.coalesce(func.sum(ApiCall.input_tokens + ApiCall.cache_read_tokens + ApiCall.cache_write_tokens), 0),
                                               func.coalesce(func.sum(ApiCall.output_tokens), 0), func.coalesce(func.sum(ApiCall.cost_usd), 0)).where(ApiCall.audit_id == audit_id, ApiCall.status == "ok")).one()
        models = list(db.scalars(select(ApiCall.model).where(ApiCall.audit_id == audit_id, ApiCall.status == "ok").distinct()))
    return {"calls": n, "tokens_in": int(tin), "tokens_out": int(tout), "cost_usd": float(cost), "models": models, "priced": "claude.ai" not in models}


def plain(x: Any) -> Any:
    """JSON-ready copy: decimals become numbers, dates become ISO strings."""
    if isinstance(x, dict):
        return {str(k): plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple, set)):
        return [plain(v) for v in x]
    if isinstance(x, Decimal):
        return round(float(x), 2)
    if isinstance(x, date):
        return x.isoformat()
    return x

