"""Interface in headless Chromium: `python -m pytest -m ui -o addopts=""`. Needs Node.js with Playwright."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from tests.fake_systems import serve
from tests.server import running

pytestmark = pytest.mark.ui
HERE = Path(__file__).parent


def _node_env() -> dict[str, str] | None:
    if not shutil.which("node"):
        return None
    env = dict(os.environ)
    if npm := shutil.which("npm"):
        root = subprocess.run([npm, "root", "-g"], capture_output=True, text=True, check=False).stdout.strip()
        env["NODE_PATH"] = os.pathsep.join(x for x in (env.get("NODE_PATH"), root) if x)
    ok = subprocess.run(["node", "-e", "require('playwright')"], env=env, capture_output=True, check=False).returncode == 0
    return env if ok else None


def test_every_section_and_button(tmp_path):
    env = _node_env()
    if env is None:
        pytest.skip("Node.js с Playwright не установлен")
    files = tmp_path / "files"
    files.mkdir()
    rows = ["Дата;Товар;Количество;Цена;Сумма", *(f"{d:02d}.10.2026;Чай;{d};300;{d * 300}" for d in range(1, 21))]
    (files / "продажи.csv").write_text("\n".join(rows), encoding="cp1251")
    (files / "долги.csv").write_text("Покупатель;Долг\nТОО Альфа;120000\nИП Бета;45000\n", encoding="utf-8")
    (files / "касса.csv").write_text("Дата;Приход;Расход\n" + "\n".join(f"{d:02d}.10.2026;{d * 1000};{d * 300}" for d in range(1, 21)), encoding="utf-8")
    for n in (1, 2):
        im = Image.new("RGB", (900, 1200), "#f4efe0")
        d = ImageDraw.Draw(im)
        for y in range(10):
            d.line((60, 160 + y * 90, 840, 160 + y * 90), fill="#7788aa", width=2)
            d.ellipse((90 + n * 37, 110 + y * 90, 130 + n * 61, 140 + y * 90 + n * 5), outline="#223", width=3)
            d.text((600, 120 + y * 90), f"{n * 1000 + y * 137}", fill="#223", font_size=34)
        im.save(files / f"страница {n}.png")
    box = tmp_path / "Обмен"
    box.mkdir()
    (box / "остатки.csv").write_text("Дата;Товар;Остаток;Сумма\n31.10.2026;Рис;5;4000\n", encoding="utf-8")
    os.utime(box / "остатки.csv", (1, 1))
    with running(tmp_path / "data") as (url, _), serve() as fake:
        shots = os.environ.get("AUDIT_SHOTS", "")
        r = subprocess.run(["node", str(HERE / "ui" / "smoke.js"), url, str(files), shots, fake.url, str(box)], env=env, capture_output=True, text=True, encoding="utf-8", timeout=240, check=False)
        print(r.stdout)
        assert r.returncode == 0, r.stdout + r.stderr
        assert fake.writes == []  # not one attempt to change anything in iiko
