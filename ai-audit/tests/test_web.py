"""The browser edition gives the same results as the installed program."""

import datetime as dt
import functools
import hashlib
import http.server
import importlib.util
import io
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import docx
import httpx
import openpyxl
import pytest
from docx.enum.section import WD_ORIENT
from docx.shared import Pt, RGBColor
from PIL import Image

from audit import demo
from tests.server import ROOT, running
from tests.test_documents import docx_file, pdf_file, xls_file
from tests.test_ui import _node_env

HERE = Path(__file__).parent


@pytest.fixture
def word():
    """web/py/docx.py under a name of its own, next to the real python-docx."""
    spec = importlib.util.spec_from_file_location("web_docx", ROOT / "web/py/docx.py")
    m = importlib.util.module_from_spec(spec)
    kept = {k: v for k, v in sys.modules.items() if k == "docx" or k.startswith("docx.")}
    sys.modules["web_docx"] = m
    try:
        spec.loader.exec_module(m)
        yield m
    finally:
        for k in [k for k in sys.modules if k == "docx" or k.startswith("docx.")]:
            del sys.modules[k]
        sys.modules.update(kept)
        sys.modules.pop("web_docx", None)


def content(module, data: bytes):
    d = module.Document(io.BytesIO(data))
    return [p.text for p in d.paragraphs], [[[c.text for c in r.cells] for r in t.rows] for t in d.tables]


def test_a_dropped_connection_does_not_stop_the_build(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("web_build", ROOT / "web" / "build.py")
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    data, asked = b"library", []

    def flaky(url, timeout):
        asked.append(url)
        if len(asked) < 3:
            raise OSError("EOF occurred in violation of protocol")
        return io.BytesIO(data)

    monkeypatch.setattr(build, "CACHE", tmp_path / "cache")
    monkeypatch.setattr(time, "sleep", lambda s: None)
    monkeypatch.setattr(build.urllib.request, "urlopen", flaky)
    sha = hashlib.sha256(data).hexdigest()
    assert build.fetch("a.whl", "https://x.example/a.whl", sha) == data and len(asked) == 3
    assert build.fetch("a.whl", "https://x.example/a.whl", sha) == data and len(asked) == 3  # taken from the cache
    with pytest.raises(SystemExit):  # something else instead of the library is still refused
        build.fetch("b.whl", "https://x.example/b.whl", "0" * 64)
    monkeypatch.setattr(build.urllib.request, "urlopen", lambda url, timeout: (_ for _ in ()).throw(OSError("нет сети")))
    with pytest.raises(OSError, match="нет сети"):
        build.fetch("c.whl", "https://x.example/c.whl", sha)


def test_word_is_read_like_python_docx(word):
    d = docx.Document()
    d.add_heading("Договор аренды", 1)
    d.add_paragraph("Плата 150 000 ₸ <в месяц> & доплата.\tСрок\nдо 2026")
    t = d.add_table(rows=3, cols=3)
    t.cell(0, 0).merge(t.cell(0, 1)).text = "Дата"
    t.cell(0, 2).text = "Сумма"
    t.cell(1, 0).merge(t.cell(2, 0)).text = "01.03.2025"
    t.cell(1, 1).text, t.cell(1, 2).text, t.cell(2, 1).text, t.cell(2, 2).text = "аренда", "150000", "свет", "20 000\n(оценка)"
    d.add_paragraph("")
    b = io.BytesIO()
    d.save(b)
    for data in (b.getvalue(), docx_file().read()):
        assert content(word, data) == content(docx, data)


def test_word_is_written_like_python_docx(word):
    def make(m, orient, pt, rgb) -> bytes:  # the calls of audit/reports/export.py
        d = m.Document()
        s = d.sections[0]
        s.orientation, s.page_width, s.page_height = orient, s.page_height, s.page_width
        d.styles["Normal"].font.name, d.styles["Normal"].font.size = "Arial", pt(10)
        r = s.header.paragraphs[0].add_run("DEMO")
        r.bold, r.font.color.rgb = True, rgb(0xC0, 0x39, 0x2B)
        d.add_heading("Аудит <1> & \"итог\"", 0)
        d.add_heading("Выручка", 1)
        d.add_heading("Карточка", 2)
        p = d.add_paragraph()
        p.add_run("Итого: ").bold = True
        p.add_run(" 300 ₸ \nсо второй строки")
        t = d.add_table(rows=1, cols=2, style="Light Grid Accent 1")
        t.rows[0].cells[0].text, t.rows[0].cells[1].text = "Статья", "Сумма"
        for c, v in zip(t.add_row().cells, ("Чай", ""), strict=True):
            c.text = v
        for row in t.rows:
            for c in row.cells:
                for p in c.paragraphs:
                    for run in p.runs:
                        run.font.size = pt(8)
        d.add_paragraph()
        b = io.BytesIO()
        d.save(b)
        return b.getvalue()

    ours, real = make(word, sys.modules["docx.enum.section"].WD_ORIENT.LANDSCAPE, word.Pt, word.RGBColor), make(docx, WD_ORIENT.LANDSCAPE, Pt, RGBColor)
    assert content(docx, ours) == content(docx, real) == content(word, real)
    a, b = docx.Document(io.BytesIO(ours)), docx.Document(io.BytesIO(real))
    assert a.sections[0].orientation == b.sections[0].orientation == WD_ORIENT.LANDSCAPE
    assert a.sections[0].header.paragraphs[0].text == "DEMO"
    assert [p.style.name for p in a.paragraphs] == [p.style.name for p in b.paragraphs]


# ---------- the whole page ----------
CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline' 'unsafe-eval' blob:; style-src 'self' 'unsafe-inline'; "
       "connect-src 'self' blob:; img-src 'self' data: blob:; worker-src 'self' blob:; font-src 'self' data:")


class Page(http.server.SimpleHTTPRequestHandler):
    """A static host with the rules of a claude.ai page: nothing may be loaded from elsewhere."""

    extensions_map = {**http.server.SimpleHTTPRequestHandler.extensions_map, ".mjs": "text/javascript", ".js": "text/javascript", ".wasm": "application/wasm", ".json": "application/json"}

    def end_headers(self):
        self.send_header("Content-Security-Policy", CSP)
        super().end_headers()

    def log_message(self, *_):
        pass


def files(to: Path) -> None:
    """What people really have: Excel new and old, CSV of Windows, PDF with text and scanned, Word, photos."""
    D = dt.datetime
    wb = openpyxl.Workbook()
    for r in (["Отчёт о продажах"], ["Дата", "Блюдо", "Количество", "Сумма, тг"], *([D(2026, 10, i), "Лагман", i, i * 1500.5] for i in range(1, 25)), ["Итого", None, 300, 450150]):
        wb.active.append(r)
    wb.save(to / "продажи.xlsx")
    (to / "выписка.csv").write_bytes("Дата;Назначение;Приход;Расход\n05.10.2026;Kaspi QR;120 000,50;\n06.10.2026;Аренда;;250 000,00\n".encode("cp1251"))
    (to / "долги.csv").write_text("Покупатель;Долг\nТОО Альфа;120000\nИП Бета;45000\n", encoding="utf-8")
    (to / "накладные.docx").write_bytes(docx_file().read())
    (to / "накладные.pdf").write_bytes(pdf_file().read())
    (to / "накладные.xls").write_bytes(xls_file().read())
    page = Image.open(io.BytesIO(next(f["data"] for f in demo.build()[0] if f.get("journal")))).convert("RGB")
    page.save(to / "страница.png")
    page.save(to / "скан.pdf")
    turned = Image.Exif()
    turned[274] = 6
    page.rotate(90, expand=True).save(to / "фото.jpg", quality=92, exif=turned)
    (to / "битый.pdf").write_bytes(b"%PDF-1.4 broken")
    (to / "пустой.csv").write_bytes(b"")


OWN = {"id", "page_id", "document_id", "journal_id", "finding", "finding_ids", "record_ids", "row_id", "refs", "overlaps", "number", "at", "created_at", "uploaded_at", "processed_at", "uploaded_by", "sha256",
       "events", "problems", "related", "similar", "period_from", "period_to"}  # numbers in the base, times, texts about Claude


def plain(x):
    """The same content whatever the order and the numbering in the database."""
    if isinstance(x, dict):
        return {k: plain(v) for k, v in x.items() if k not in OWN}
    if isinstance(x, list):
        return sorted((plain(v) for v in x), key=lambda v: json.dumps(v, ensure_ascii=False, sort_keys=True))
    if isinstance(x, (int, float)) and not isinstance(x, bool):
        return round(float(x), 2)
    return "Claude" if isinstance(x, str) and "Claude" in x else x  # why there is no Claude differs


def installed(url: str, dir_: Path) -> dict:
    """The same work in the installed program."""
    with httpx.Client(base_url=f"{url}/api", headers={"X-Audit": "1"}, trust_env=False, timeout=60) as c:
        c.post("/setup", json={"login": "owner", "password": "owner-password"}).raise_for_status()

        def settled(b: int) -> list[dict]:
            for _ in range(300):
                docs = c.get(f"/businesses/{b}/documents").json()
                if not any(d["status"] in ("queued", "processing") for d in docs):
                    return docs
                time.sleep(0.2)
            raise AssertionError("документы не обработаны")

        b = c.post("/demo").json()["id"]
        settled(b)
        f = c.get(f"/businesses/{b}/filters").json()
        a = c.post(f"/businesses/{b}/audits", json={"use_ai": False, "period_from": f["from"], "period_to": f["to"]}).json()["id"]
        while c.get(f"/audits/{a}").json()["status"] == "running":
            time.sleep(0.2)
        out = {"report": c.get(f"/audits/{a}/report/json").json(), "files": {}, "rejected": []}
        b = c.post("/businesses", json={"name": "Кафе", "kind": "cafe", "currency": "₸", "about": ""}).json()["id"]
        for p in sorted(dir_.iterdir()):
            out["rejected"] += [x["name"] for x in c.post(f"/businesses/{b}/documents", files=[("files", (p.name, p.read_bytes()))]).json()["rejected"]]
        for d in settled(b):
            out["files"][d["name"]] = {"doc": c.get(f"/documents/{d['id']}").json(), "records": c.get(f"/documents/{d['id']}/records?limit=500").json()}
        return out


@pytest.mark.ui
def test_the_page_counts_like_the_installed_program(tmp_path):
    env = _node_env()
    if env is None:
        pytest.skip("Node.js с Playwright не установлен")
    own, out, dist = tmp_path / "files", tmp_path / "out", tmp_path / "dist"
    own.mkdir()
    out.mkdir()
    files(own)
    r = subprocess.run([sys.executable, str(ROOT / "web/build.py"), str(dist)], capture_output=True, text=True, encoding="utf-8", env={**os.environ, "PYTHONUTF8": "1"}, timeout=300, check=False)
    assert r.returncode == 0, r.stdout + r.stderr
    made = [f for f in dist.rglob("*") if f.is_file()]
    # what claude.ai accepts
    assert len(made) <= 256 and sum(f.stat().st_size for f in made) < 64 << 20 and max(f.stat().st_size for f in made) < 32 << 20
    assert {f.suffix for f in made} <= {".html", ".js", ".mjs", ".css", ".json", ".wasm", ".txt", ".ttf", ".jpg", ".webp", ".webm", ".mp4"}

    web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Page, directory=str(dist)))
    threading.Thread(target=web.serve_forever, daemon=True).start()
    try:
        r = subprocess.run(["node", str(HERE / "ui" / "web.js"), f"http://127.0.0.1:{web.server_port}/", str(own), str(out)], env=env, capture_output=True, text=True, encoding="utf-8", timeout=240, check=False)
    finally:
        web.shutdown()
        web.server_close()
    print(r.stdout)
    assert r.returncode == 0, r.stdout + r.stderr
    page = json.loads((out / "result.json").read_text(encoding="utf-8"))
    with running(tmp_path / "data") as (url, _):
        real = installed(url, own)

    assert len(real["report"]["evidence"]) > 15
    assert plain(page["report"]) == plain(real["report"])
    assert page["rejected"] == real["rejected"] == ["пустой.csv"]
    assert page["files"].keys() == real["files"].keys()
    for name, doc in real["files"].items():
        mine, its = plain(page["files"][name]), plain(doc)
        assert mine == its, name
    assert sum(len(x["records"]["rows"]) for x in real["files"].values()) > 30

    book = openpyxl.load_workbook(out / "report.xlsx")
    assert "Карточки" in book.sheetnames
    text = "\n".join(p.text for p in docx.Document(str(out / "report.docx")).paragraphs)
    assert all(s["title"] in text for s in real["report"]["sections"])
    import pdfplumber
    with pdfplumber.open(out / "report.pdf") as pdf:
        assert "Подтверждённые потери" in "".join(p.extract_text() for p in pdf.pages)
