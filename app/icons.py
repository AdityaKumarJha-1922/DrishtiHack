"""Picture icons from the Windows colour-emoji font (no reading needed).

Rendered with Pillow into images; Tk shows them on buttons. Text is never
drawn with Pillow (it cannot shape Devanagari); Tk draws all text.
"""
from __future__ import annotations

import os
from functools import lru_cache
from typing import Dict, Tuple

from PIL import Image, ImageDraw, ImageFont

#: Task id -> emoji. Task ids are stored in the session (English), labels come
#: from the language file key "task_<id>".
TASKS: Tuple[Tuple[str, str], ...] = (
    ("reading", "📖"),
    ("sewing", "🪡"),
    ("phone", "📱"),
    ("shop", "🏪"),
    ("computer", "💻"),
    ("cooking", "🔪"),
    ("writing", "✍️"),
    ("other", "🔷"),       # "Other work": anything not listed (G2)
)
TASK_EMOJI: Dict[str, str] = dict(TASKS)
GENERIC_TASK = "🔷"

ICON = {
    "language": "🗣️",
    "speaker": "🔊",
    "camera": "📷",
    "sheet": "📃",   # the A4 sheet (card below is the patient's card: one emoji per meaning)
    "eye": "👁️",
    "glasses": "👓",
    "ok": "✅",
    "fail": "❌",
    "stop": "🛑",
    "done": "✅",    # same meaning as ok (success), so the same emoji
    "card": "📄",
    "copy": "📋",    # also the Result step icon (docs/UI_PLAN.md StepBar: 🗣 📷 👁 📖 🔍 📋)
    "tasks": "📖",   # Tasks step icon
    "helper": "🔧",  # HelperBand
    "new": "🔄",
    "back": "⬅️",
    "next": "➡️",
    "up": "⬆️",
    "near": "🔍",
    "far": "↔️",
    "demo": "🎬",
    "mic": "🎤",     # voice stop is listening (G3)
    "closer": "⏪",  # focus test: bring the camera closer (G3)
    "away": "⏩",    # focus test: move the camera away (G3)
}

VARIATION_SELECTOR = chr(0xFE0F)
#: Colour emoji fonts, first one found wins: Windows (vector, any size),
#: macOS Apple Color Emoji and Linux Noto Color Emoji (bitmap strikes: only
#: certain pixel sizes load, so they are drawn at a strike size and scaled).
EMOJI_FONTS = (
    (os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "seguiemj.ttf"), ()),
    ("/System/Library/Fonts/Apple Color Emoji.ttc", (160, 96, 64)),
    ("/usr/share/fonts/truetype/noto/NotoColorEmoji.ttf", (109,)),
)
EMOJI_FONT = next((p for p, _ in EMOJI_FONTS if os.path.isfile(p)), EMOJI_FONTS[0][0])
EMOJI_STRIKES = dict(EMOJI_FONTS).get(EMOJI_FONT, ())


@lru_cache(maxsize=256)
def emoji_image(emoji: str, size: int, badge: str = "") -> Image.Image:
    """RGBA image of an emoji at ``size`` px, optional small badge emoji bottom-right.

    Falls back to a plain circle if the emoji font is missing.
    """
    # Pillow lays out the invisible variation selector U+FE0F as a glyph of its
    # own, which pushes the picture off-centre; the colour glyph does not need it.
    emoji = emoji.replace(VARIATION_SELECTOR, "")
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    try:
        _draw_emoji(img, emoji, size)
    except OSError:
        d.ellipse((size * 0.1, size * 0.1, size * 0.9, size * 0.9), fill=(255, 212, 0, 255))
    if badge:
        b = emoji_image(badge, max(8, size // 2))
        img.alpha_composite(b, (size - b.width, size - b.height))
    return img


def _draw_emoji(img: Image.Image, emoji: str, size: int, font_path: str = "", strikes=None) -> None:
    """Draw ``emoji`` centred at 78 % of ``size``. Bitmap emoji fonts are drawn at
    one of their own strike sizes and scaled to fit."""
    font_path = font_path or EMOJI_FONT
    strikes = EMOJI_STRIKES if strikes is None else strikes
    glyph_px = int(size * 0.78)
    if not strikes:
        font = ImageFont.truetype(font_path, glyph_px)
        ImageDraw.Draw(img).text((size / 2, size / 2), emoji, font=font, anchor="mm", embedded_color=True)
        return
    last_error = None
    for strike in strikes:
        try:
            font = ImageFont.truetype(font_path, strike)
        except OSError as exc:  # this pixel size is not in the font
            last_error = exc
            continue
        big = Image.new("RGBA", (int(strike * 1.4), int(strike * 1.4)), (0, 0, 0, 0))
        ImageDraw.Draw(big).text((big.width / 2, big.height / 2), emoji, font=font, anchor="mm", embedded_color=True)
        box = big.getbbox()
        if box is None:
            return
        glyph = big.crop(box)
        scale = glyph_px / max(glyph.width, glyph.height)
        glyph = glyph.resize((max(1, round(glyph.width * scale)), max(1, round(glyph.height * scale))), Image.LANCZOS)
        img.alpha_composite(glyph, ((size - glyph.width) // 2, (size - glyph.height) // 2))
        return
    raise last_error or OSError("no usable emoji font size")


def task_emoji(task_id: str) -> str:
    return TASK_EMOJI.get(task_id, GENERIC_TASK)
