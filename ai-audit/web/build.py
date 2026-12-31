"""Builds the browser edition: python web/build.py [folder, web/dist by default].

Takes the program as it is, adds Python for browsers (Pyodide) and the libraries, and
writes a folder that any static host can serve. Archives are checked against the
SHA-256 in packages.txt. Run it with the program's own Python: DEMO pictures are drawn here.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import shutil
import sys
import tarfile
import time
import urllib.request
import zipfile
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPException
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP = HERE.parent
CACHE = HERE / ".cache"
sys.path.insert(0, str(APP))

# Parts of the libraries that this program never reaches.
SKIP = re.compile(r"""
    \.dist-info/(?!METADATA$) | ^sqlalchemy/(testing/|dialects/(?!sqlite/|__init__|_typing)|ext/mypy/) | ^pydantic/v1/ | ^pdfminer/cmap/ | ^pypdfium2_cli/ | \.data/
  | ^openpyxl/(?:.*/)?tests/ | ^reportlab/(?:graphics/(?:samples|testshapes|testdrawings)|fonts/) | ^charset_normalizer/cli/ | ^fastapi/\.agents/ | ^certifi/.*\.pem | ^anyio/pytest_plugin | ^httpx/_main
""", re.X)
KEEP = re.compile(r"\.(py|txt|json|typed)$|METADATA$|^pypdfium2_cfg/")
PDF = ("pdfminer", "pdfplumber", "pypdfium2", "charset_normalizer")
REPORT = ("reportlab",)


def fetch(name: str, url: str, sha: str) -> bytes:
    f = CACHE / name
    if not f.exists() or hashlib.sha256(f.read_bytes()).hexdigest() != sha:
        CACHE.mkdir(exist_ok=True)
        for pause in (2, 5, 15, 0):  # one dropped connection must not stop the build
            try:
                with urllib.request.urlopen(url, timeout=120) as r:  # noqa: S310 - fixed https addresses
                    f.write_bytes(r.read())
                break
            except (OSError, HTTPException):
                if not pause:
                    raise
                time.sleep(pause)
    data = f.read_bytes()
    if hashlib.sha256(data).hexdigest() != sha:
        raise SystemExit(f"{name}: контрольная сумма не совпала")
    return data


def packages() -> list[tuple[str, str, str]]:
    rows = [x.split() for x in (HERE / "packages.txt").read_text().splitlines() if x and not x.startswith("#")]
    return [(n, u, s) for n, u, s in rows]


def lines(files: list[tuple[str, str]]) -> str:
    return "[\n" + ",\n".join(json.dumps({"path": p, "text": t}, ensure_ascii=False) for p, t in files) + "\n]\n"


def build(out: Path) -> None:
    if out.exists() and any(out.iterdir()) and not (out / "files.json").exists():
        raise SystemExit(f"{out}: здесь чужие файлы, а сборка очищает папку. Укажите пустую")
    rows = packages()
    with ThreadPoolExecutor(8) as ex:
        got = list(ex.map(lambda r: fetch(*r), rows))
    shutil.rmtree(out, ignore_errors=True)
    lib, py = out / "lib", out / "python"
    lib.mkdir(parents=True)
    py.mkdir()

    texts: dict[str, list[tuple[str, str]]] = {"core": [], "pdf": [], "report": []}
    groups: dict[str, list[dict]] = {"core": [], "pdf": [], "report": []}
    notices: list[str] = []

    def native(group: str, name: str, to: str, data: bytes) -> None:
        (lib / name).write_bytes(data)
        groups[group].append({"name": name, "to": to})

    for (name, _, _), data in zip(rows, got, strict=True):
        if name.endswith(".tgz"):  # Pyodide itself
            with tarfile.open(fileobj=io.BytesIO(data)) as t:
                part = {n: t.extractfile(f"package/{n}").read() for n in ("pyodide.mjs", "pyodide.asm.mjs", "pyodide.asm.wasm", "pyodide-lock.json", "python_stdlib.zip")}  # type: ignore[union-attr]
            stdlib = zipfile.ZipFile(io.BytesIO(part.pop("python_stdlib.zip")))
            (lib / "stdlib.json").write_text(lines([(i.filename, stdlib.read(i).decode()) for i in stdlib.infolist() if not i.is_dir()]), encoding="utf-8")
            for n, b in part.items():
                (py / n).write_bytes(b)
            continue
        group = "pdf" if name.startswith(PDF) else "report" if name.startswith(REPORT) else "core"
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for i in z.infolist():
                p = i.filename
                if re.search(r"dist-info/(licenses/.*|LICENSE.*|LICENCE.*|COPYING.*)$", p) and not i.is_dir():
                    notices.append(f"===== {name.split('-')[0]}: {p}\n\n{z.read(i).decode('utf-8', 'replace')}\n")
                if i.is_dir() or SKIP.search(p):
                    continue
                if p.endswith(".so") and not p.startswith("charset_normalizer/"):  # that one has a pure version beside
                    native(group, Path(p).name.split(".")[0].strip("_") + ".wasm", f"/site/{p}", z.read(i))
                elif KEEP.search(p):
                    texts[group].append((f"/site/{p}", z.read(i).decode()))

    app = [(f"/app/{p.relative_to(APP).as_posix()}", p.read_text(encoding="utf-8")) for p in sorted((APP / "audit").rglob("*.py")) if p.name not in ("cli.py", "__main__.py")]
    app += [(f"/app/{p.relative_to(HERE / 'py').as_posix()}", p.read_text(encoding="utf-8")) for p in sorted((HERE / "py").rglob("*.py"))]
    app.append(("/app/frontend/index.html", "<!doctype html><title>AI Audit</title>"))
    (lib / "app.json").write_text(lines(app), encoding="utf-8")
    groups["core"].append({"name": "app.json"})
    for g, files in texts.items():
        (lib / f"{g}.json").write_text(lines(files), encoding="utf-8")
        groups[g].append({"name": f"{g}.json"})
    for n in ("DejaVuSans.ttf", "DejaVuSans-Bold.ttf"):
        native("report", n, f"/app/audit/assets/fonts/{n}", (APP / "audit/assets/fonts" / n).read_bytes())

    from audit import demo

    for f in demo.build()[0]:
        if f.get("journal"):
            n = int(re.search(r"стр\. (\d+)", f["name"]).group(1))  # type: ignore[union-attr]
            native("core", f"demo-{n}.jpg", f"/app/audit_web/demo/page-{n}.jpg", f["data"])

    shutil.copytree(APP / "frontend/js", out / "js")
    shutil.copytree(APP / "frontend/css", out / "css")
    shutil.copytree(APP / "frontend/img", out / "img", ignore=shutil.ignore_patterns("*.md", "app-*.png"))
    for n in ("index.html", "page.js", "worker.js"):
        shutil.copy(HERE / n, out / n)
    notices.insert(0, (APP / "audit/assets/fonts/LICENSE-DejaVu.txt").read_text())
    (out / "licenses.txt").write_text("Программа использует Pyodide (MPL-2.0, https://pyodide.org) и перечисленные библиотеки.\n\n" + "\n".join(notices), encoding="utf-8")

    h = hashlib.sha256()
    for f in sorted(out.rglob("*")):
        if f.is_file():
            h.update(f.read_bytes())
    first = sum((lib / f["name"]).stat().st_size for f in groups["core"]) + (lib / "stdlib.json").stat().st_size
    (out / "files.json").write_text(json.dumps({"build": h.hexdigest()[:12], "first": first, "groups": groups}, ensure_ascii=False, indent=1), encoding="utf-8")

    all_files = [f for f in out.rglob("*") if f.is_file()]
    big = max(all_files, key=lambda f: f.stat().st_size)
    print(f"{out}: файлов {len(all_files)}, всего {sum(f.stat().st_size for f in all_files) / 1048576:.1f} МБ, самый большой {big.name} {big.stat().st_size / 1048576:.1f} МБ, до первого экрана {first / 1048576:.1f} МБ")


if __name__ == "__main__":
    build(Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else HERE / "dist")
