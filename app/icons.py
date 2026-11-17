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
)
TASK_EMOJI: Dict[str, str] = dict(TASKS)
GENERIC_TASK = "🔷"

ICON = {
    "language": "🗣️",
    "speaker": "🔊",
    "camera": "📷",
    "sheet": "📄",
    "eye": "👁️",
    "glasses": "👓",
    "ok": "✅",
    "fail": "❌",
    "stop": "🛑",
    "done": "✅",
    "card": "📄",
    "copy": "📋",
    "new": "🔄",
    "back": "⬅️",
    "next": "➡️",
    "up": "⬆️",
    "near": "🔍",
    "far": "↔️",
    "demo": "🎬",
}

VARIATION_SELECTOR = chr(0xFE0F)
EMOJI_FONT = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "seguiemj.ttf")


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
        font = ImageFont.truetype(EMOJI_FONT, int(size * 0.78))
        d.text((size / 2, size / 2), emoji, font=font, anchor="mm", embedded_color=True)
    except OSError:
        d.ellipse((size * 0.1, size * 0.1, size * 0.9, size * 0.9), fill=(255, 212, 0, 255))
    if badge:
        b = emoji_image(badge, max(8, size // 2))
        img.alpha_composite(b, (size - b.width, size - b.height))
    return img


def task_emoji(task_id: str) -> str:
    return TASK_EMOJI.get(task_id, GENERIC_TASK)
