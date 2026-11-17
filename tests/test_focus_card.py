"""tools/make_focus_card.py: A4 page size, exact print-check bar, no missing glyphs."""
from __future__ import annotations

import importlib.util
import os
import re
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parents[1]
pytest.importorskip("uharfbuzz")
if not os.path.isfile(os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "Nirmala.ttc")):
    pytest.skip("Windows fonts (Nirmala UI, Times New Roman, Arial) not available", allow_module_level=True)

spec = importlib.util.spec_from_file_location("make_focus_card", ROOT / "tools" / "make_focus_card.py")
FC = importlib.util.module_from_spec(spec)
spec.loader.exec_module(FC)


def test_pdf_is_a4(tmp_path):
    pdf = FC.build(str(tmp_path / "card.pdf"))
    data = Path(pdf).read_bytes()
    box = re.search(rb"/MediaBox\s*\[\s*0\s+0\s+([\d.]+)\s+([\d.]+)\s*\]", data)
    w_pt, h_pt = float(box.group(1)), float(box.group(2))
    assert w_pt * 25.4 / 72 == pytest.approx(210.0, abs=0.1)
    assert h_pt * 25.4 / 72 == pytest.approx(297.0, abs=0.1)


def test_print_check_bar_is_50_mm(tmp_path):
    from PIL import Image

    png = FC.build(str(tmp_path / "card.png"))
    dark = np.array(Image.open(png).convert("L")) < 128
    mm = 25.4 / 300
    rows = range(int(206 / mm), int(240 / mm))

    def longest(row):
        best = cur = 0
        for v in row:
            cur = cur + 1 if v else 0
            best = max(best, cur)
        return best

    run_mm = max(longest(dark[r]) for r in rows) * mm
    assert run_mm == pytest.approx(FC.CHECK_BAR_MM + 0.3, abs=0.25)   # bar + 0.3 mm end tick


def test_target_text_size_and_shaping():
    times, hindi = FC.Typeface("times.ttf"), FC.Typeface("Nirmala.ttc", 0)
    # 5 pt = 1.764 mm em: path height of a capital H in Times ~ 0.662 em
    p = times.path("H", 0, 0, FC.TARGET_PT)
    assert p.get_extents().height == pytest.approx(0.662 * 5 * 25.4 / 72, rel=0.03)
    # HarfBuzz reorders the i-matra before its consonant: सि -> [ि, स]
    # (a lone ि is shaped as [ि, dotted circle], so compare its first glyph only)
    gids = [i.codepoint for i, _ in hindi.shape("सि")]
    assert gids == [hindi.shape("ि")[0][0].codepoint, hindi.shape("स")[0][0].codepoint]


def test_missing_glyph_is_an_error():
    arial = FC.Typeface("arial.ttf")
    with pytest.raises(ValueError, match="cannot draw"):
        arial.path("फ़ोकस", 0, 0, 8)
