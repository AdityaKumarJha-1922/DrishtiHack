"""Reusable Tk widgets of the patient app.

Widgets draw text with Tk only (Pillow cannot shape Hindi); pictures come from
app/icons.py. They never touch the camera: they are fed ``LiveFrame`` objects
that the worker thread published.
"""
from __future__ import annotations

import tkinter as tk
from typing import List, Optional

import cv2
import numpy as np
from PIL import Image, ImageTk

from app.icons import emoji_image
from app.ui.theme import BG, FG, GREEN, MUTED, PANEL, RED, YELLOW
from app.worker import LiveFrame


class LiveView:
    """Mirrored camera image with a quality border, big number, status line and progress bar."""

    def __init__(self, parent, width: int, height: int, font_big, font_text) -> None:
        self.w, self.h = int(width), int(height)
        self.canvas = tk.Canvas(parent, width=self.w, height=self.h, bg=PANEL, highlightthickness=0)
        c = self.canvas
        self.img_item = c.create_image(0, 0, anchor="nw")
        self.border = c.create_rectangle(4, 4, self.w - 4, self.h - 4, outline=MUTED, width=8)
        self.quad = c.create_polygon(0, 0, 0, 0, outline=GREEN, fill="", width=5, state="hidden")
        self.marks: List[int] = []
        self.big = c.create_text(self.w / 2, self.h * 0.42, text="", fill=FG, font=font_big)
        self.text_bg = c.create_rectangle(10, self.h - 72, self.w - 10, self.h - 12, fill=BG, outline="",
                                          state="hidden")
        self.text = c.create_text(self.w / 2, self.h - 42, text="", fill=FG, font=font_text, width=self.w - 30)
        self.bar = c.create_rectangle(0, self.h - 10, 0, self.h, fill=YELLOW, outline="")
        self.photo = None
        self._placeholder = None
        self.last: Optional[LiveFrame] = None

    def _placeholder_photo(self):
        if self._placeholder is None:
            img = Image.new("RGB", (self.w, self.h), (22, 22, 22))
            face = emoji_image("🙂", int(self.h * 0.45))
            img.paste(face, ((self.w - face.width) // 2, int(self.h * 0.12)), face)
            self._placeholder = ImageTk.PhotoImage(img)
        return self._placeholder

    def show(self, lf: LiveFrame) -> None:
        self.last = lf
        if lf.image is None:
            self.canvas.itemconfigure(self.img_item, image=self._placeholder_photo())
        else:
            small = cv2.resize(lf.image, (self.w, self.h), interpolation=cv2.INTER_AREA)
            rgb = cv2.cvtColor(cv2.flip(small, 1), cv2.COLOR_BGR2RGB)
            self.photo = ImageTk.PhotoImage(Image.fromarray(rgb))
            self.canvas.itemconfigure(self.img_item, image=self.photo)
        colour = GREEN if lf.ok else (RED if lf.found else MUTED)
        self.canvas.itemconfigure(self.border, outline=colour)
        p = lf.progress
        self.canvas.coords(self.bar, 0, self.h - 12, 0 if p is None else self.w * min(max(p, 0.0), 1.0), self.h)

    def set_text(self, text: str, colour: str = FG) -> None:
        self.canvas.itemconfigure(self.text, text=text, fill=colour)
        self.canvas.itemconfigure(self.text_bg, state="normal" if text else "hidden")

    def set_big(self, text: str, colour: str = FG) -> None:
        self.canvas.itemconfigure(self.big, text=text, fill=colour)

    def set_border(self, colour: str) -> None:
        self.canvas.itemconfigure(self.border, outline=colour)

    # image px <-> canvas px (the display is mirrored)
    def to_canvas(self, x: float, y: float, size) -> tuple:
        w, h = size
        return ((w - 1 - x) * self.w / w, y * self.h / h)

    def to_image(self, cx: float, cy: float, size) -> tuple:
        w, h = size
        return (w - 1 - cx * w / self.w, cy * h / self.h)

    def show_quad(self, quad: Optional[np.ndarray], size) -> None:
        if quad is None:
            self.canvas.itemconfigure(self.quad, state="hidden")
            return
        pts = [v for x, y in np.asarray(quad).reshape(-1, 2) for v in self.to_canvas(x, y, size)]
        self.canvas.coords(self.quad, *pts)
        self.canvas.itemconfigure(self.quad, state="normal")

    def mark(self, cx: float, cy: float) -> None:
        r = 12
        self.marks.append(self.canvas.create_oval(cx - r, cy - r, cx + r, cy + r, outline=YELLOW, width=4))

    def clear_marks(self) -> None:
        for m in self.marks:
            self.canvas.delete(m)
        self.marks.clear()


# Re-exported so screen modules can import colours from one place.
__all__ = ["LiveView", "BG", "FG", "GREEN", "MUTED", "PANEL", "RED", "YELLOW"]
