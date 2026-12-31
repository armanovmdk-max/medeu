"""Export of a stored report: PDF, Excel, Word, JSON. The data is not recalculated here."""

from __future__ import annotations

import io
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from xml.sax.saxutils import escape

from audit.engine.detectors import m

FONTS = Path(__file__).resolve().parents[1] / "assets" / "fonts"
MIME = {"pdf": "application/pdf", "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "json": "application/json"}
AI_NOTE = "Текст подготовлен Claude. Числа посчитаны программой."


def _date(s: str | None) -> str:
    return f"{s[8:10]}.{s[5:7]}.{s[:4]}" if s else "—"


def _evidence_rows(e: dict[str, Any]) -> list[list[str]]:
    return [[f"#{r['id']}", r["document"], r["page"] or "—", str(r["row"]), _date(r["date"]), m(r["amount"]) if r["amount"] is not None else "—", r["what"] or "—"] for r in e["records"]]


EVIDENCE_HEAD = ["Запись", "Документ", "Лист / страница", "Строка", "Дата", "Сумма", "Содержание"]


def _facts(d: dict[str, Any], e: dict[str, Any]) -> list[tuple[str, str]]:
    cur = d["head"]["currency"]
    f = [("Проблема", e["problem"]), ("Расчёт", e["formula"]), ("Сумма", f"{m(e['amount'])} {cur}" if e["amount"] is not None else "не рассчитывается"), ("Уверенность", f"{e['confidence'] * 100:.0f}%"),
         ("Другие объяснения", "; ".join(e["alternatives"])), ("Проверить человеку", "; ".join(e["checks"])), ("Контроль", e["qc_note"]), ("Комментарий Claude", e["ai_comment"]),
         ("Та же сумма учтена в", ", ".join(e["overlaps"]))]
    return [(k, v) for k, v in f if v]


def to_json(d: dict[str, Any]) -> bytes:
    return json.dumps(d, ensure_ascii=False, indent=2).encode()


def _kit(size: tuple[float, float]) -> SimpleNamespace:
    """Fonts, styles and a table in the look of the program."""
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import LongTable, Paragraph, TableStyle

    pdfmetrics.registerFont(TTFont("DV", str(FONTS / "DejaVuSans.ttf")))
    pdfmetrics.registerFont(TTFont("DVB", str(FONTS / "DejaVuSans-Bold.ttf")))
    ink, accent, grid = colors.HexColor("#16202c"), colors.HexColor("#1f5fae"), colors.HexColor("#c9d3de")
    base = ParagraphStyle("b", fontName="DV", fontSize=9, leading=12.5, textColor=ink)
    h1, h2 = ParagraphStyle("h1", base, fontName="DVB", fontSize=20, leading=26), ParagraphStyle("h2", base, fontName="DVB", fontSize=13, leading=17, spaceBefore=10, spaceAfter=5, textColor=accent, keepWithNext=1)
    h3, cell = ParagraphStyle("h3", base, fontName="DVB", fontSize=9.5, leading=13, spaceBefore=8, spaceAfter=3, keepWithNext=1), ParagraphStyle("c", base, fontSize=7.2, leading=9.2, splitLongWords=1)
    head, note = ParagraphStyle("ch", cell, fontName="DVB"), ParagraphStyle("n", base, fontSize=8, leading=11, textColor=colors.HexColor("#5a6b7d"))
    width = size[0] - 30 * mm
    P = lambda t, st=base: Paragraph(escape(str(t)).replace("\n", "<br/>"), st)  # noqa: E731

    def grid_table(cols: list[str], rows: list[list[Any]]) -> LongTable:
        weight = [max(5, min(46, max([len(c) * 0.9] + [min(60, len(str(r[i]))) for r in rows[:60]]))) for i, c in enumerate(cols)]
        t = LongTable([[P(c, head) for c in cols]] + [[P(v, cell) for v in r] for r in rows], colWidths=[width * w / sum(weight) for w in weight], repeatRows=1)
        t.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, grid), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e8eef5")), ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 2.5),
                               ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5), ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3)]))
        return t

    return SimpleNamespace(P=P, base=base, h1=h1, h2=h2, h3=h3, note=note, table=grid_table, mm=mm, colors=colors)


def to_pdf(d: dict[str, Any]) -> bytes:
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer

    k = _kit(landscape(A4))
    P, base, h1, h2, h3, note, grid_table, mm, colors = k.P, k.base, k.h1, k.h2, k.h3, k.note, k.table, k.mm, k.colors
    h = d["head"]
    story: list[Any] = [P(h["title"], h1), P(f"{h['business']}. Период: {_date(h['period_from'])} — {_date(h['period_to'])}. Предварительный отчёт, составлен {_date(h['created_at'])}."), Spacer(1, 6),
                        P("Главное", h2), P(d["summary"])]
    if d["summary_by"] == "claude":
        story.append(P(AI_NOTE, note))
    for s in d["sections"]:
        story.append(P(f"{s['n']}. {s['title']}", h2))
        story += [P(t) for t in s["text"]]
        for a in s["ai"]:
            story += [P(f"{a['agent']} (Claude): {a['text']}", note)]
        for t in s["tables"]:
            story += [Spacer(1, 4), grid_table(t["columns"], t["rows"])]
    if d["evidence"]:
        story += [PageBreak(), P("Приложение 1. Карточки и доказательства", h2)]
        for e in d["evidence"]:
            story += [P(f"{e['number']}. {e['title']}", h3), P(f"{e['category']}" + (" · гипотеза Claude" if e["origin"] == "claude" else ""), note)]
            story += [Paragraph(f"<font name='DVB'>{escape(k)}:</font> {escape(v)}", base) for k, v in _facts(d, e)]
            if e["records"]:
                story += [Spacer(1, 3), grid_table(EVIDENCE_HEAD, _evidence_rows(e))]
                if e["total_records"] > len(e["records"]):
                    story.append(P(f"Показано {len(e['records'])} из {e['total_records']} записей. Полный список — в системе.", note))
    if d["withdrawn"]:
        story += [P("Приложение 2. Снятые карточки", h2), grid_table(["Карточка", "Название", "Почему снята"], [[w["number"], w["title"], w["why"]] for w in d["withdrawn"]])]
    story += [P("Приложение 3. Контрольные суммы оригиналов", h2), grid_table(["Документ", "SHA-256"], [[x["name"], x["sha256"]] for x in d["documents"]])]
    ai = d.get("ai") or {}
    story += [Spacer(1, 8), P((f"Запросов к Claude: {ai['calls']}" + (f", стоимость {ai['cost_usd']:.2f} $." if ai.get("priced", True) else " через аккаунт claude.ai. Их цена не измеряется.")) if ai.get("calls") else "Claude при подготовке отчёта не использовался: все выводы сделаны расчётом.", note)]

    def page(c: Any, doc: Any) -> None:
        c.saveState()
        c.setFont("DV", 7.5)
        c.setFillColor(colors.HexColor("#5a6b7d"))
        c.drawString(15 * mm, 8 * mm, h["title"])
        c.drawRightString(landscape(A4)[0] - 15 * mm, 8 * mm, f"стр. {doc.page}")
        if h["demo"]:
            c.setFont("DVB", 110)
            c.setFillColor(colors.HexColor("#c0392b"), alpha=0.07)
            c.translate(landscape(A4)[0] / 2, landscape(A4)[1] / 2)
            c.rotate(28)
            c.drawCentredString(0, -30, "DEMO")
        c.restoreState()

    out = io.BytesIO()
    SimpleDocTemplate(out, pagesize=landscape(A4), leftMargin=15 * mm, rightMargin=15 * mm, topMargin=13 * mm, bottomMargin=15 * mm, title=h["title"], author="AI Audit Command Center").build(story, onFirstPage=page, onLaterPages=page)
    return out.getvalue()


def guide_pdf(d: dict[str, Any]) -> bytes:
    """A sheet for the client: what to prepare and how the access is limited."""
    from reportlab.lib.pagesizes import A4
    from reportlab.platypus import SimpleDocTemplate, Spacer

    k = _kit(A4)
    story: list[Any] = [k.P(d["title"], k.h1), k.P(d["for"], k.note), Spacer(1, 6), k.P(d["intro"])]
    for s in d["sections"]:
        story.append(k.P(s["title"], k.h2))
        if s.get("text"):
            story += [k.P(s["text"]), Spacer(1, 4)]
        story += [x for n, t in enumerate(s.get("steps") or [], 1) for x in (k.P(f"{n}. {t}"), Spacer(1, 3))]
        if s.get("table"):
            story.append(k.table(s["table"]["columns"], s["table"]["rows"]))
    if d["note"]:
        story += [Spacer(1, 10), k.P(d["note"], k.note)]

    def page(c: Any, doc: Any) -> None:
        c.setFont("DV", 7.5)
        c.setFillColor(k.colors.HexColor("#5a6b7d"))
        c.drawString(15 * k.mm, 8 * k.mm, "AI Audit Command Center")
        c.drawRightString(A4[0] - 15 * k.mm, 8 * k.mm, f"стр. {doc.page}")

    out = io.BytesIO()
    SimpleDocTemplate(out, pagesize=A4, leftMargin=15 * k.mm, rightMargin=15 * k.mm, topMargin=13 * k.mm, bottomMargin=15 * k.mm, title=d["title"], author="AI Audit Command Center").build(story, onFirstPage=page, onLaterPages=page)
    return out.getvalue()


def to_xlsx(d: dict[str, Any]) -> bytes:
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    demo = d["head"]["demo"]

    def sheet(title: str, cols: list[str], rows: list[list[Any]]) -> None:
        ws = wb.create_sheet(title[:31])
        if demo:
            ws.append(["DEMO: все данные вымышлены"])
            ws["A1"].font = Font(bold=True, color="C0392B")
        ws.append(cols)
        top = ws.max_row
        for c in ws[top]:
            c.font, c.fill, c.alignment = Font(bold=True), PatternFill("solid", fgColor="E8EEF5"), Alignment(wrap_text=True, vertical="top")
        for r in rows:
            ws.append([None] * len(cols))
            for i, v in enumerate(r, 1):
                c = ws.cell(ws.max_row, i, v if not isinstance(v, str) else v[:32000])
                if isinstance(v, str):
                    c.data_type = "s"  # text from documents never becomes a formula
                    c.alignment = Alignment(wrap_text=True, vertical="top")
                elif isinstance(v, float):
                    c.number_format = "#,##0.00"
        for i, c in enumerate(cols, 1):
            ws.column_dimensions[get_column_letter(i)].width = min(60, max(12, len(c) + 2, *(len(str(r[i - 1] or "")) * 0.6 for r in rows[:100])) if rows else 14)
        ws.freeze_panes = ws.cell(top + 1, 1)

    h = d["head"]
    sheet("Сводка", ["Показатель", "Значение"], [["Отчёт", h["title"]], ["Предприятие", h["business"]], ["Период", f"{_date(h['period_from'])} — {_date(h['period_to'])}"], ["Главное", d["summary"]],
                                                ["Подтверждённые потери", d["totals"]["confirmed_loss"]["amount"]], ["Расчётные отклонения", d["totals"]["deviation"]["amount"]], ["Операции для проверки", d["totals"]["suspicious"]["amount"]],
                                                ["Экономия по документам, в месяц", d["saving"]["confirmed"]], ["Прогноз экономии и прибыли, в месяц", d["saving"]["forecast"]], *[["Ограничение", x] for x in d["limits"]]])
    sheet("Показатели", ["Раздел", "Показатель", "Значение", "Точность", "Как посчитано", "Записей"], [[s["title"], *r] for s in d["sections"] for t in s["tables"] if t["columns"][0] == "Показатель" for r in t["rows"]])
    sheet("Карточки", ["Номер", "Категория", "Название", "Сумма", "Проблема", "Расчёт", "Уверенность", "Другие объяснения", "Проверить", "Контроль", "Комментарий Claude"], [
        [e["number"], e["category"], e["title"], e["amount"], e["problem"], e["formula"], e["confidence"], "; ".join(e["alternatives"]), "; ".join(e["checks"]), e["qc_note"], e["ai_comment"]] for e in d["evidence"]])
    sheet("Доказательства", ["Карточка", *EVIDENCE_HEAD], [[e["number"], f"#{r['id']}", r["document"], r["page"], r["row"], _date(r["date"]), r["amount"], r["what"]] for e in d["evidence"] for r in e["records"]])
    sheet("Рекомендации", ["Код", "Рекомендация", "Проблема", "Причина", "Решение", "Вид", "Экономия в месяц", "Прибыль в месяц", "Разово", "Расчёт", "Срок, дней", "Стоимость", "Окупаемость", "Приоритет", "Комментарий Claude"], [
        [r["rule"], r["title"], r["problem"], r["cause"], r["solution"], "по документам" if r["saving_kind"] == "confirmed" else "прогноз", r["saving_month"], r["profit_month"], r["once"], r["formula"], r["days"], r["cost"], r["payback"], r["priority"],
         r["ai_comment"]] for r in d["recommendations"]])
    sheet("План", ["Срок", "Действие", "Зачем", "Основание"], [[n, s["action"], s["why"], ", ".join(s["refs"])] for k, n in (("days_7", "7 дней"), ("days_30", "30 дней"), ("days_90", "90 дней")) for s in d["plan"][k]])
    sheet("Документы", ["Документ", "SHA-256"], [[x["name"], x["sha256"]] for x in d["documents"]])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def to_docx(d: dict[str, Any]) -> bytes:
    import docx
    from docx.enum.section import WD_ORIENT
    from docx.shared import Pt, RGBColor

    doc = docx.Document()
    sec = doc.sections[0]
    sec.orientation, sec.page_width, sec.page_height = WD_ORIENT.LANDSCAPE, sec.page_height, sec.page_width
    doc.styles["Normal"].font.name, doc.styles["Normal"].font.size = "Arial", Pt(10)
    h = d["head"]
    if h["demo"]:
        r = sec.header.paragraphs[0].add_run("DEMO: все данные вымышлены")
        r.bold, r.font.color.rgb = True, RGBColor(0xC0, 0x39, 0x2B)

    def tab(cols: list[str], rows: list[list[Any]]) -> None:
        t = doc.add_table(rows=1, cols=len(cols), style="Light Grid Accent 1")
        for i, c in enumerate(cols):
            t.rows[0].cells[i].text = c
        for row in rows:
            cells = t.add_row().cells
            for i, v in enumerate(row):
                cells[i].text = str(v)
        for row in t.rows:
            for c in row.cells:
                for p in c.paragraphs:
                    for run in p.runs:
                        run.font.size = Pt(8)
        doc.add_paragraph()

    doc.add_heading(h["title"], 0)
    doc.add_paragraph(f"{h['business']}. Период: {_date(h['period_from'])} — {_date(h['period_to'])}. Предварительный отчёт.")
    doc.add_heading("Главное", 1)
    doc.add_paragraph(d["summary"])
    if d["summary_by"] == "claude":
        doc.add_paragraph(AI_NOTE)
    for s in d["sections"]:
        doc.add_heading(f"{s['n']}. {s['title']}", 1)
        for x in s["text"]:
            doc.add_paragraph(x)
        for a in s["ai"]:
            doc.add_paragraph(f"{a['agent']} (Claude): {a['text']}")
        for t in s["tables"]:
            tab(t["columns"], t["rows"])
    if d["evidence"]:
        doc.add_heading("Приложение. Карточки и доказательства", 1)
        for e in d["evidence"]:
            doc.add_heading(f"{e['number']}. {e['title']}", 2)
            for k, v in _facts(d, e):
                p = doc.add_paragraph()
                p.add_run(f"{k}: ").bold = True
                p.add_run(v)
            if e["records"]:
                tab(EVIDENCE_HEAD, _evidence_rows(e))
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


EXPORT = {"pdf": to_pdf, "xlsx": to_xlsx, "docx": to_docx, "json": to_json}
