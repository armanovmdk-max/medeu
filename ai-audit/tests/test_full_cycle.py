"""The whole way through the HTTP API without Claude: files, audit, dashboard, cards, report, exports. The numbers must be the same everywhere."""

import io
import re
import sqlite3
from datetime import datetime
from decimal import Decimal as D

import openpyxl
import pytest

from audit.core import config
from audit.engine.values import parse_number
from tests.test_api import admin, business, server, upload, wait  # noqa: F401
from tests.test_documents import photo
from tests.test_real_files import OSV, Shop, book


def run_audit(c, biz):
    r = c.post(f"/api/businesses/{biz}/audits", json={})
    assert r.status_code == 200, r.text
    a = wait(lambda: c.get(f"/api/audits/{r.json()['id']}").json(), lambda x: x["status"] in ("done", "error", "stopped"), 90)
    assert a["status"] == "done" and {t["status"] for t in a["tasks"]} <= {"done", "review"}, [(t["title"], t["status"], t["error"]) for t in a["tasks"]]
    return a


def texts(c, audit_id):
    """Text of every export."""
    out = {}
    for fmt in ("json", "xlsx", "docx", "pdf"):
        r = c.get(f"/api/audits/{audit_id}/report/{fmt}")
        assert r.status_code == 200 and len(r.content) > 1000, fmt
        if fmt == "xlsx":
            wb = openpyxl.load_workbook(io.BytesIO(r.content))
            out[fmt] = " ".join(str(v) for ws in wb for row in ws.iter_rows(values_only=True) for v in row if v is not None)
        elif fmt == "docx":
            import docx
            d = docx.Document(io.BytesIO(r.content))
            out[fmt] = " ".join([p.text for p in d.paragraphs] + [x.text for t in d.tables for row in t.rows for x in row.cells])
        elif fmt == "pdf":
            import pdfplumber
            with pdfplumber.open(io.BytesIO(r.content)) as pdf:
                out[fmt] = " ".join(p.extract_text() or "" for p in pdf.pages)
        else:
            out[fmt] = r.text
    return {k: re.sub(r"\s", "", v) for k, v in out.items()}


def check_everywhere(c, biz, a):
    """Every number of the dashboard opens its records; cards are recomputed from the database apart from the program."""
    m = c.get(f"/api/businesses/{biz}/metrics?step=month").json()
    for step in ("day", "week"):
        assert c.get(f"/api/businesses/{biz}/metrics?step={step}").status_code == 200
    for k, v in m["metrics"].items():
        one = c.get(f"/api/businesses/{biz}/metrics/{k}").json()
        assert one["value"] == v["value"] and (one["total"] > 0 or v["value"] is None or v["parts"]), k
    rep = c.get(f"/api/audits/{a['id']}/report").json()
    assert [s["n"] for s in rep["sections"]] == list(range(1, 20)) and all(s["text"] or s["tables"] or s["ai"] for s in rep["sections"])
    files = texts(c, a["id"])
    flat = re.sub(r"\s", "", str(rep["sections"]))
    for k in ("revenue", "opex", "net_profit", "purchases", "payroll"):
        if (v := m["metrics"][k]["value"]) is not None:
            shown = f"{abs(v):,.0f}".replace(",", "") if float(v).is_integer() else f"{abs(v):,.2f}".replace(",", "").replace(".", ",").rstrip("0")
            assert shown in flat and all(shown in t for f, t in files.items()), (k, shown)
    db = sqlite3.connect(config.get_settings().data_dir / "audit.db")
    found = c.get(f"/api/audits/{a['id']}/findings").json()["items"]
    for f in found:
        card = c.get(f"/api/findings/{f['id']}").json()
        terms = card["terms"]
        assert card["evidence"] and all(f["number"] in t for t in files.values()), f["number"]
        if f["amount"] is None or not terms:
            continue
        s = D(0)
        for t in terms:
            col = {"amount": "amount", "qty": "qty", "cost": "cost"}[t["field"]]
            for i in t["records"]:
                v = db.execute(f"select {col} from records where id = ?", (i,)).fetchone()[0]
                s += D(v or 0) / {"amount": 100, "cost": 100, "qty": 10000}[col] * D(t["factor"]) * t["sign"]  # stored as whole numbers
        assert abs(abs(s) - D(str(f["amount"]))) <= 1, (f["number"], f["title"], s, f["amount"])
    return m["metrics"], found, rep


def test_a_whole_business(server):  # noqa: F811
    c, shop = admin(server()), Shop(7)
    biz = business(c)
    upload(c, biz, *((n, f.getvalue()) for n, f in shop.files()))
    metrics, found, rep = check_everywhere(c, biz, run_audit(c, biz))
    assert {k: D(str(metrics[k]["value"])) for k in shop.truth()} == shop.truth()
    assert {"STK-01", "ACC-08"} <= {f["rule"] for f in found}
    assert not any("ОПиУ" in x and "дважды" in x for x in rep["limits"]) and any("целиком не сложены" in x for x in rep["limits"])


DAYS = range(1, 29)
CASES = {
    "only debts": [("долги.xlsx", [["Контрагент", "Нам должны", "Мы должны"], ["ТОО Альфа", 100000, None], ["ИП Бета", None, 45000]])],
    "only a cash book": [("касса.xlsx", [["Дата", "Остаток на начало", "Приход", "Расход", "Остаток на конец"], *([datetime(2025, 3, d), 0, 1000 * d, 300, 1000 * d - 300 - (500 if d == 9 else 0)] for d in DAYS)])],
    "only months": [("опиу.xlsx", [["Показатель", "Январь 2025", "Февраль 2025"], ["Выручка", 1000000, 1200000], ["Себестоимость", 350000, 420000], ["Аренда", 200000, 200000]])],
    "only a bank": [("выписка.xlsx", [["Дата", "Контрагент", "Дебет", "Кредит", "Назначение платежа"], *([datetime(2025, 3, d), "ТОО Альфа", None, 5000, "Оплата за услуги"] for d in DAYS), [datetime(2025, 3, 5), "ИП Дом", 90000, None, "Аренда"]])],
    "only the accountant": [("осв.xlsx", [["Оборотно-сальдовая ведомость за Март 2025 г."], ["Счет", "Наименование счета", *OSV[0][1:]], [None, None, *OSV[1][1:]], ["1210", "Покупатели", 100, None, 500, 450, 150, None], ["6010", "Доход", None, None, 1650, 1650, None, None]])],
    "one sale": [("продажи.xlsx", [["Дата", "Товар", "Сумма"], [datetime(2025, 3, 1), "Чай", 300]])],
}


@pytest.mark.parametrize("name", CASES)
def test_little_data_is_not_a_mistake(server, name):  # noqa: F811
    c = admin(server())
    biz = business(c)
    res = upload(c, biz, *((n, book(rows).getvalue()) for n, rows in CASES[name]))
    if name == "only debts":  # the table has no date: the person gives it once for the whole document
        doc = f"/api/documents/{res['accepted'][0]['id']}"
        d = c.get(doc).json()
        assert d["status"] == "review" and "Укажите дату документа" in d["problems"][0]
        assert c.patch(doc, json={"doc_date": "2025-03-31"}).status_code == 200
        d = wait(lambda: c.get(doc).json(), lambda x: x["status"] not in ("queued", "processing"))
        assert (d["status"], d["doc_date"], d["problems"]) == ("done", "2025-03-31", [])
    metrics, found, _ = check_everywhere(c, biz, run_audit(c, biz))
    v = {k: x["value"] for k, x in metrics.items() if x["value"] is not None}
    if name == "only debts":
        assert (v["receivable"], v["payable"]) == (100000, 45000) and "revenue" not in v
    if name == "only a cash book":
        assert v["revenue"] == sum(1000 * d for d in DAYS) and metrics["revenue"]["status"] == "estimate" and any(f["amount"] == 500 for f in found)
    if name == "only months":
        assert (v["revenue"], v["net_profit"]) == (2200000, 1030000)
    if name == "only the accountant":
        assert v["receivable"] == 150 and "revenue" not in v
    if name == "one sale":
        assert v["revenue"] == 300 and "net_profit" not in v


def test_paper_only_without_claude(server):  # noqa: F811
    """No recognition service: a person types the rows from the photo and gets the same audit."""
    c = admin(server())
    biz = business(c, kind="banya")
    j = c.post(f"/api/businesses/{biz}/journals", json={"title": "Тетрадь", "kind": "cash"}).json()["id"]
    b = photo(3).getvalue()
    doc = upload(c, biz, ("стр 1.jpg", b), journal_id=j)["accepted"][0]["id"]
    d = c.get(f"/api/documents/{doc}").json()
    assert d["status"] == "waiting_ai"
    for day, amount in ((1, 25000), (2, 31000), (4, 28000)):
        r = c.post(f"/api/documents/{doc}/records", json={"kind": "sale", "date": f"2025-03-0{day}", "amount": amount, "page_id": d["pages"][0]["id"], "text": "посещения", "status": "confirmed"})
        assert r.status_code == 200, r.text
    assert c.post(f"/api/documents/{doc}/records", json={"kind": "expense", "date": "2025-03-02", "amount": 9000, "category": "electricity", "status": "confirmed"}).status_code == 200
    metrics, _, rep = check_everywhere(c, biz, run_audit(c, biz))
    assert (metrics["revenue"]["value"], metrics["opex"]["value"]) == (84000, 9000)
    assert parse_number("84 000") == 84000 and any("внесённых вручную: 4" in t for s in rep["sections"] for t in s["text"])
