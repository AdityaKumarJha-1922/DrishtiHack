"""Printable focus card for the near/far point tests -> print/focus_card.pdf (A4).

    .venv\\Scripts\\python.exe tools\\make_focus_card.py

The page has four identical cards to cut out, a strip of "look here" dots to
stick right beside the camera lens, and a 50 mm print-check bar.

PRINT AT 100 % / "Actual size" (never "Fit to page"); measure the bar.

Each card has one boxed target of 5-point text: English and digits in Times New
Roman (N-notation sizes are defined for Times New Roman, so these lines are
N5 when printed at 100 %) and a Hindi line in Nirmala UI at the same 5-point
size (not a standardised N-size; it only gives Hindi readers familiar
letters). The patient watches only the boxed text: the near/far point is
where THAT text blurs, so the same card must be used for all trials.

This is a target for Nayan Mitra's pre-consultation focus tests, not a
validated vision test chart.

Text is shaped with HarfBuzz (``uharfbuzz``) and drawn as vector glyph
outlines, so Devanagari is correct (Pillow and matplotlib cannot shape it) and
every size is exact in millimetres.
"""
from __future__ import annotations

import argparse
import os
from typing import List, Tuple

from fontTools.pens.basePen import BasePen
from fontTools.ttLib import TTFont
from matplotlib.figure import Figure
from matplotlib.patches import Circle, FancyBboxPatch, PathPatch, Rectangle
from matplotlib.path import Path

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
FONTS = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
OUT = os.path.join(ROOT, "print", "focus_card.pdf")

PAGE_W, PAGE_H = 210.0, 297.0          # A4, mm
PT_MM = 25.4 / 72.0                    # 1 typographic point in mm
TARGET_PT = 5.0                        # boxed target text size
CHECK_BAR_MM = 50.0

INK, GREY, CUT = "#000000", "#555555", "#9a9a9a"

HINDI_TARGET = "हर सुबह हम पानी भरते हैं और बगीचे में खिले फूलों को ध्यान से देखते हैं।"
ENGLISH_TARGET = "The small boat sailed slowly across the quiet river while the town was still asleep."
DIGITS_TARGET = "3 8 5 2 9 6 4 7 1 0 5 8 2 6 3 9 7 4"


# --------------------------------------------------------------------------
# Shaped text as vector paths
# --------------------------------------------------------------------------

class _PathPen(BasePen):
    """fontTools pen -> matplotlib path vertices/codes (font units)."""

    def __init__(self, glyphset) -> None:
        super().__init__(glyphset)
        self.verts: List[Tuple[float, float]] = []
        self.codes: List[int] = []

    def _moveTo(self, p):
        self.verts.append(p)
        self.codes.append(Path.MOVETO)

    def _lineTo(self, p):
        self.verts.append(p)
        self.codes.append(Path.LINETO)

    def _curveToOne(self, p1, p2, p3):
        self.verts += [p1, p2, p3]
        self.codes += [Path.CURVE4] * 3

    def _qCurveToOne(self, p1, p2):
        self.verts += [p1, p2]
        self.codes += [Path.CURVE3] * 2

    def _closePath(self):
        self.verts.append((0.0, 0.0))
        self.codes.append(Path.CLOSEPOLY)


class Typeface:
    """One font face: HarfBuzz shaping + fontTools outlines."""

    def __init__(self, filename: str, index: int = 0) -> None:
        import uharfbuzz as hb

        path = os.path.join(FONTS, filename)
        self._hb = hb
        self.tt = TTFont(path, fontNumber=index) if filename.lower().endswith(".ttc") else TTFont(path)
        self.glyphset = self.tt.getGlyphSet()
        face = hb.Face(hb.Blob.from_file_path(path), index)
        self.font = hb.Font(face)
        self.upem = face.upem
        self._outlines = {}

    def shape(self, text: str):
        buf = self._hb.Buffer()
        buf.add_str(text)
        buf.guess_segment_properties()
        self._hb.shape(self.font, buf, {"kern": True, "liga": True})
        return list(zip(buf.glyph_infos, buf.glyph_positions))

    def width_mm(self, text: str, size_pt: float) -> float:
        return sum(p.x_advance for _, p in self.shape(text)) * size_pt * PT_MM / self.upem

    def _outline(self, gid: int):
        if gid not in self._outlines:
            pen = _PathPen(self.glyphset)
            self.glyphset[self.tt.getGlyphName(gid)].draw(pen)
            self._outlines[gid] = (pen.verts, pen.codes)
        return self._outlines[gid]

    def path(self, text: str, x_mm: float, baseline_mm: float, size_pt: float, align: str = "left") -> Path:
        """Compound path of the shaped text; y axis points UP (mm)."""
        s = size_pt * PT_MM / self.upem
        if align != "left":
            w = self.width_mm(text, size_pt)
            x_mm -= w if align == "right" else w / 2.0
        verts, codes, pen_x = [], [], 0
        for info, pos in self.shape(text):
            if info.codepoint == 0:  # .notdef: this font lacks a character (would print as an empty box)
                raise ValueError(f"font {self.tt['name'].getDebugName(4)!r} cannot draw {text!r}")
            gv, gc = self._outline(info.codepoint)
            ox, oy = pen_x + pos.x_offset, pos.y_offset
            verts += [(x_mm + (vx + ox) * s, baseline_mm + (vy + oy) * s) for vx, vy in gv]
            codes += gc
            pen_x += pos.x_advance
        if not verts:
            return Path([(x_mm, baseline_mm)], [Path.MOVETO])
        return Path(verts, codes)

    def wrap(self, text: str, size_pt: float, width_mm: float) -> List[str]:
        lines, cur = [], ""
        for word in text.split():
            trial = f"{cur} {word}".strip()
            if cur and self.width_mm(trial, size_pt) > width_mm:
                lines.append(cur)
                cur = word
            else:
                cur = trial
        if cur:
            lines.append(cur)
        return lines


class Page:
    """A4 page in mm with the origin at the TOP-left (y grows downwards)."""

    def __init__(self) -> None:
        self.fig = Figure(figsize=(PAGE_W / 25.4, PAGE_H / 25.4), facecolor="white")
        self.ax = self.fig.add_axes([0, 0, 1, 1])
        self.ax.set_xlim(0, PAGE_W)
        self.ax.set_ylim(0, PAGE_H)
        self.ax.set_axis_off()
        self.fonts = {
            "hi": Typeface("Nirmala.ttc", 0),
            "hi_bold": Typeface("Nirmala.ttc", 1),
            "times": Typeface("times.ttf"),
            "ui": Typeface("arial.ttf"),
            "ui_bold": Typeface("arialbd.ttf"),
        }

    def y(self, top_mm: float) -> float:
        return PAGE_H - top_mm

    def text(self, font: str, text: str, x: float, top_baseline: float, size_pt: float, color: str = INK,
             align: str = "left") -> None:
        p = self.fonts[font].path(text, x, self.y(top_baseline), size_pt, align)
        self.ax.add_patch(PathPatch(p, facecolor=color, edgecolor="none", lw=0))

    def para(self, font: str, text: str, x: float, top: float, size_pt: float, width: float,
             color: str = INK, leading: float = 1.35) -> float:
        """Wrapped paragraph; returns the y (from top) below it."""
        line_h = size_pt * PT_MM * leading
        y = top + size_pt * PT_MM
        for line in self.fonts[font].wrap(text, size_pt, width):
            self.text(font, line, x, y, size_pt, color)
            y += line_h
        return y - size_pt * PT_MM + line_h * 0.4

    def rect(self, x, top, w, h, **kw) -> None:
        self.ax.add_patch(Rectangle((x, self.y(top + h)), w, h, **kw))

    def save(self, path: str, dpi: int = 300) -> str:
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self.fig.savefig(path, dpi=dpi, facecolor="white")
        return path


# --------------------------------------------------------------------------
# Layout
# --------------------------------------------------------------------------

CARD_W, CARD_H = 90.0, 86.0
CARD_POS = [(10.0, 12.0), (110.0, 12.0), (10.0, 106.0), (110.0, 106.0)]


def draw_card(pg: Page, x: float, top: float) -> None:
    pad = 6.0
    inner = CARD_W - 2 * pad
    pg.ax.add_patch(FancyBboxPatch((x, pg.y(top + CARD_H)), CARD_W, CARD_H, boxstyle="round,pad=0,rounding_size=3",
                                   fill=False, ec=CUT, lw=0.6, ls=(0, (3, 2))))
    pg.text("hi_bold", "नयन मित्र", x + pad, top + 9.5, 12)
    pg.text("ui_bold", "Nayan Mitra", x + CARD_W - pad, top + 9.5, 10, align="right")
    pg.text("ui", "focus card · ", x + pad, top + 15.0, 7.5, GREY)
    pg.text("hi", "फ़ोकस कार्ड", x + pad + pg.fonts["ui"].width_mm("focus card · ", 7.5), top + 15.0, 7.5, GREY)

    y = top + 19.0
    y = pg.para("hi", "कैमरे के ठीक बगल में पकड़ें। सिर्फ़ डिब्बे के अंदर के छोटे अक्षरों को देखें।", x + pad, y, 9.5, inner)
    y = pg.para("ui", "Hold right next to the camera. Look only at the small text inside the box.",
                x + pad, y + 0.5, 8, inner, GREY)

    box_top = y + 3.0
    pg.text("ui", "5 pt  (N5 for the English lines)", x + pad, box_top - 0.8, 6, GREY)
    box_pad = 3.0
    lines: List[Tuple[str, str]] = []
    for font, text in (("hi", HINDI_TARGET), ("times", ENGLISH_TARGET), ("times", DIGITS_TARGET),
                       ("hi", HINDI_TARGET), ("times", ENGLISH_TARGET)):
        lines += [(font, line) for line in pg.fonts[font].wrap(text, TARGET_PT, inner - 2 * box_pad)]
    line_h = TARGET_PT * PT_MM * 1.55
    box_h = box_pad * 2 + line_h * len(lines)
    pg.ax.add_patch(FancyBboxPatch((x + pad, pg.y(box_top + box_h)), inner, box_h,
                                   boxstyle="round,pad=0,rounding_size=1.5", fill=False, ec=INK, lw=1.4))
    ty = box_top + box_pad + TARGET_PT * PT_MM
    for font, line in lines:
        pg.text(font, line, x + pad + box_pad, ty, TARGET_PT)
        ty += line_h

    y = box_top + box_h + 4.0
    y = pg.para("hi", "ये अक्षर धुंधले होते ही “रुको” बोलें।", x + pad, y, 9.5, inner)
    pg.para("ui", "Say “stop” the moment this text blurs. Use the same card for every try.", x + pad, y + 0.5, 8,
            inner, GREY)


def draw_bottom(pg: Page) -> None:
    top = 206.0
    pg.text("ui_bold", "Look-here dots", 10, top, 8.5)
    pg.text("ui", "cut one out and stick it right beside the camera lens  ·", 10 + pg.fonts["ui_bold"].width_mm(
        "Look-here dots ", 8.5), top, 8.5, GREY)
    pg.text("hi", "कैमरे के ठीक बगल में चिपकाएँ", 10 + pg.fonts["ui_bold"].width_mm("Look-here dots ", 8.5)
            + pg.fonts["ui"].width_mm("cut one out and stick it right beside the camera lens  · ", 8.5), top, 8.5, GREY)
    for i in range(8):
        cx, cy = 16.0 + i * 13.0, pg.y(top + 9.0)
        pg.ax.add_patch(Circle((cx, cy), 5.0, fill=False, ec=CUT, lw=0.5, ls=(0, (2, 1.5))))
        pg.ax.add_patch(Circle((cx, cy), 3.0, fc=INK, ec="none"))
        pg.ax.add_patch(Circle((cx, cy), 0.9, fc="white", ec="none"))

    # Print check bar (exact 50 mm) with end ticks.
    bx, by = 120.0, top + 7.0
    pg.rect(bx, by, CHECK_BAR_MM, 2.0, fc=INK, ec="none")
    for xx in (bx, bx + CHECK_BAR_MM):
        pg.rect(xx - 0.15, by - 1.5, 0.3, 5.0, fc=INK, ec="none")
    pg.text("ui_bold", "50 mm print check", bx, by + 8.0, 8)
    pg.text("ui", "Print at 100 % / Actual size. This bar must measure 50 mm.", bx, by + 12.0, 7, GREY)
    pg.text("hi", "100% पर छापें; यह पट्टी 50 मिमी होनी चाहिए।", bx, by + 16.5, 8, GREY)
    pg.text("ui", "Nayan Mitra pre-consultation focus target. Not a validated vision test chart.  "
                  "English lines: N5 (Times New Roman 5 pt); Hindi line: Nirmala UI 5 pt, not a standard N-size.",
            10, 240.0, 6, GREY)


def build(path: str = OUT) -> str:
    pg = Page()
    for x, top in CARD_POS:
        draw_card(pg, x, top)
    draw_bottom(pg)
    return pg.save(path)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=OUT)
    ap.add_argument("--png", default="", help="also write a PNG preview (300 dpi) to this path")
    args = ap.parse_args()
    print("wrote", build(args.out))
    if args.png:
        pg_path = build(args.png)
        print("wrote", pg_path)


if __name__ == "__main__":
    main()
