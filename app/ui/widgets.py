"""Reusable Tk widgets of the patient app.

Widgets draw text with Tk only (Pillow cannot shape Hindi); pictures come from
app/icons.py. They never touch the camera: they are fed ``LiveFrame`` objects
that the worker thread published.

Apart from ``LiveView``, every widget here is a building block without app logic:
it gets the sizes, fonts and colours it needs as arguments and knows nothing
about the flow or the language. Screens take them from ``NayanApp`` (``app.font``,
``app.instruction``, ``app.helper_band``, ``app.toast``). Fonts are Tk tuples such
as ``("Segoe UI", -23, "bold")``; colours default to the tokens of app/ui/theme.py.
A widget keeps its own Tk images, so the caller only has to pack it.
"""
from __future__ import annotations

import math
import tkinter as tk
from dataclasses import dataclass
from typing import Callable, List, Optional, Sequence, Tuple

import cv2
import numpy as np
from PIL import Image, ImageTk

from app.icons import ICON, emoji_image
from app.ui.theme import BG, DARK, FG, GREEN, HELPER, MUTED, PANEL, RED, SECONDARY, YELLOW
from app.worker import LiveFrame


def _photo(widget, image: Image.Image) -> ImageTk.PhotoImage:
    """A Tk image for ``widget``'s interpreter; the caller must keep it referenced."""
    return ImageTk.PhotoImage(image, master=widget)


def _faded(image: Image.Image, factor: float) -> Image.Image:
    """The same picture, ``factor`` times as opaque, so it sinks into the dark background."""
    out = image.copy()
    out.putalpha(out.getchannel("A").point(lambda v: int(v * factor)))
    return out


class LiveView:
    """Mirrored camera image with coaching: quality border, face-oval guide, one hint line at the top,
    a status line at the bottom, a big number and a progress ring.

    ``app.live_view`` sets ``coach`` (show hints and the face guide) and ``target_cm``
    (wanted distance range for the hints); the app feeds every new frame to ``show``.
    """

    def __init__(self, parent, width: int, height: int, font_big, font_text, font_hint=None,
                 font_ring=None) -> None:
        self.w, self.h = int(width), int(height)
        self.coach = False
        self.target_cm: Optional[Tuple[float, float]] = None
        self.canvas = tk.Canvas(parent, width=self.w, height=self.h, bg=PANEL, highlightthickness=0)
        c = self.canvas
        self.img_item = c.create_image(0, 0, anchor="nw")
        self.border = c.create_rectangle(4, 4, self.w - 4, self.h - 4, outline=MUTED, width=8)
        # Face guide: where the face should sit (centre, about a third of the width).
        gw, gh = self.w * 0.30, self.h * 0.70
        self.guide = c.create_oval(self.w / 2 - gw / 2, self.h * 0.42 - gh / 2, self.w / 2 + gw / 2,
                                   self.h * 0.42 + gh / 2, outline=MUTED, width=4, dash=(10, 8), state="hidden")
        self.quad = c.create_polygon(0, 0, 0, 0, outline=GREEN, fill="", width=5, state="hidden")
        self.marks: List[int] = []
        self.big = c.create_text(self.w / 2, self.h * 0.42, text="", fill=FG, font=font_big)
        # One coaching hint at the top (yellow band), the screen's own status line at the bottom.
        self.hint_bg = c.create_rectangle(10, 10, self.w - 10, 68, fill=YELLOW, outline="", state="hidden")
        self.hint = c.create_text(self.w / 2, 39, text="", fill=DARK, font=font_hint or font_text,
                                  width=self.w - 40, state="hidden")
        self.text_bg = c.create_rectangle(10, self.h - 72, self.w - 10, self.h - 12, fill=BG, outline="",
                                          state="hidden")
        self.text = c.create_text(self.w / 2, self.h - 42, text="", fill=FG, font=font_text, width=self.w - 30)
        self.bar = c.create_rectangle(0, self.h - 10, 0, self.h, fill=YELLOW, outline="", state="hidden")
        ring_px = int(min(self.w, self.h) * 0.26)
        self.ring = ProgressRing(c, size=ring_px, font=font_ring or font_text, bg=PANEL)
        self.ring_item = c.create_window(self.w - 16, 16 + 0, window=self.ring, anchor="ne", state="hidden")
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
        self.set_progress(lf.progress)

    def set_progress(self, progress: Optional[float], seconds: Optional[float] = None) -> None:
        """Show the progress ring (0..1) in the top-right corner; None hides it."""
        if seconds is not None:
            self.ring._seconds = float(seconds)
        if progress is None:
            self.canvas.itemconfigure(self.ring_item, state="hidden")
            return
        self.ring.set_progress(progress)
        self.canvas.itemconfigure(self.ring_item, state="normal")

    def set_hint(self, text: str) -> None:
        """The one coaching hint (top band); empty hides it."""
        state = "normal" if text else "hidden"
        self.canvas.itemconfigure(self.hint, text=text, state=state)
        self.canvas.itemconfigure(self.hint_bg, state=state)
        if text:
            box = self.canvas.bbox(self.hint)
            if box:
                self.canvas.coords(self.hint_bg, 10, 10, self.w - 10, box[3] + 10)

    def set_guide(self, state: str) -> None:
        """Face-oval guide: "hidden", "idle" (grey), "good" (green) or "bad" (yellow)."""
        if state == "hidden":
            self.canvas.itemconfigure(self.guide, state="hidden")
            return
        colour = {"good": GREEN, "bad": YELLOW}.get(state, MUTED)
        self.canvas.itemconfigure(self.guide, state="normal", outline=colour, dash=() if state == "good" else (10, 8))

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


# --------------------------------------------------------------------------
# Building blocks of the screens (docs/UI_PLAN.md "Components"). No app logic.
# --------------------------------------------------------------------------

@dataclass
class _Step:
    """One step of a StepBar: its widgets, canvas items and Tk images."""
    icon: str
    canvas: tk.Canvas
    icon_item: int
    ring_item: int
    ok_back: int          # dark disc between the icon and the ✅
    ok_item: int
    label: tk.Label
    bright: ImageTk.PhotoImage
    faded: ImageTk.PhotoImage


class StepBar(tk.Frame):
    """Where the patient is in the flow: one icon per step with a short label under it.

    ``steps`` is a sequence of ``(icon, label)``. After ``set_step(n)`` the steps
    before ``n`` are done (a green ✅ over the corner of the icon), step ``n`` is
    the current one (yellow ring, bold label) and the rest are still to come (dim).
    The state is never shown by colour alone: done has the ✅, current has the ring.
    """

    def __init__(self, parent, steps: Sequence[Tuple[str, str]] = (), *, size: int, font,
                 font_current=None, ring: str = YELLOW, current: str = FG, done: str = FG,
                 future: str = MUTED, dim: float = 0.4, ok: str = ICON["ok"], **kw) -> None:
        """:param size: side of the icon box in px (the ring is drawn inside it)."""
        kw.setdefault("bg", BG)
        super().__init__(parent, **kw)
        self._size, self._line = int(size), max(2, int(size) // 16)
        self._ring, self._ok, self._dim = ring, ok, dim
        self._colours = {"done": done, "current": current, "future": future}
        self._font = self._font_current = None
        self._step: Optional[int] = None
        self._cells: List[_Step] = []
        self._ok_photo = None
        self.set_steps(steps, font=font, font_current=font_current)

    def set_steps(self, steps: Sequence[Tuple[str, str]], *, font, font_current=None) -> None:
        """Show ``(icon, label)`` pairs; call again when the language changes labels or fonts."""
        steps = list(steps)
        if [c.icon for c in self._cells] != [icon for icon, _ in steps]:
            self._build([icon for icon, _ in steps])
        self._font, self._font_current = font, font_current or font
        for cell, (_, label) in zip(self._cells, steps):
            cell.label.configure(text=label)
        self.set_step(self._step or 0)

    def set_step(self, step: int) -> None:
        """Mark every step for "step ``step`` is on screen" (0 = the first one)."""
        self._step = step
        for i, c in enumerate(self._cells):
            state = "done" if i < step else "current" if i == step else "future"
            shown = {"done": ("hidden", "normal", "normal"), "current": ("normal", "hidden", "hidden"),
                     "future": ("hidden", "hidden", "hidden")}[state]
            c.canvas.itemconfigure(c.icon_item, image=c.faded if state == "future" else c.bright)
            for item, visibility in zip((c.ring_item, c.ok_back, c.ok_item), shown):
                c.canvas.itemconfigure(item, state=visibility)
            c.label.configure(font=self._font_current if state == "current" else self._font,
                              fg=self._colours[state])

    @property
    def labels(self) -> List[tk.Label]:
        return [c.label for c in self._cells]

    def _build(self, icons: Sequence[str]) -> None:
        for w in self.winfo_children():
            w.destroy()
        s, line, bg = self._size, self._line, self["bg"]
        icon_px, ok_px = s - 2 * line - 4, max(8, s // 2)     # icon inside the ring; ✅ half as big
        self._ok_photo = _photo(self, emoji_image(self._ok, ok_px))
        self._cells = []
        for icon in icons:
            cell = tk.Frame(self, bg=bg)
            c = tk.Canvas(cell, width=s, height=s, bg=bg, highlightthickness=0)
            pic = emoji_image(icon, icon_px)
            bright, faded = _photo(self, pic), _photo(self, _faded(pic, self._dim))
            icon_item = c.create_image(s / 2, s / 2, image=bright)
            ring_item = c.create_oval(line / 2, line / 2, s - line / 2, s - line / 2, outline=self._ring, width=line,
                                      state="hidden")
            ok_back = c.create_oval(s - line - ok_px, s - line - ok_px, s - line, s - line, fill=bg, outline=bg,
                                    state="hidden")
            ok_item = c.create_image(s - line, s - line, image=self._ok_photo, anchor="se", state="hidden")
            lbl = tk.Label(cell, text="", bg=bg)
            c.pack(side="top")
            lbl.pack(side="top")
            cell.pack(side="left", padx=max(6, s // 5))
            self._cells.append(_Step(icon, c, icon_item, ring_item, ok_back, ok_item, lbl, bright, faded))


class InstructionBanner(tk.Frame):
    """The one instruction of a screen, in Instruction size, with a 🔊 button at its left.

    The button calls ``on_speak`` (the app repeats the prompt). ``wrap`` is the width
    the whole banner may take; the text wraps to fit in next to the button.
    """

    def __init__(self, parent, text: str, *, font, wrap: int, icon_size: int,
                 on_speak: Optional[Callable] = None, icon: str = ICON["speaker"], bg: str = BG, fg: str = FG,
                 button_bg: str = SECONDARY, **kw) -> None:
        kw.setdefault("bg", bg)
        super().__init__(parent, **kw)
        padx, gap = int(icon_size * 0.4), int(icon_size * 0.5)
        used = 0
        self.btn: Optional[tk.Button] = None
        if on_speak is not None:
            self._photo = _photo(self, emoji_image(icon, int(icon_size)))
            self.btn = tk.Button(self, image=self._photo, command=on_speak, bg=button_bg, fg=fg,
                                 activebackground=fg, relief="flat", bd=0, padx=padx, pady=int(icon_size * 0.15),
                                 takefocus=0, cursor="hand2")
            self.btn.pack(side="left", anchor="center")
            used = icon_size + 2 * padx + 2 + gap       # button incl. its focus ring, and the gap
        self.label = tk.Label(self, text=text, font=font, fg=fg, bg=self["bg"], justify="left", anchor="w",
                              wraplength=max(0, int(wrap) - used))
        self.label.pack(side="left", fill="both", expand=True, padx=(gap if used else 0, 0))

    def set_text(self, text: str) -> None:
        self.label.configure(text=text)


class Toast(tk.Frame):
    """Short message that slides in at the bottom of ``parent`` and leaves again after ``ms``.

    ``parent`` is the content area, so the toast rests just above the action bar;
    it slides in from behind the bar (a widget is clipped to its parent). ``kind``
    is "error" (red, ❌) or "ok" (green, ✅): the state is never shown by colour alone.
    The toast is destroyed with the other children of ``parent``, e.g. when the screen changes.
    """

    #: kind -> background, text colour, icon
    STYLES = {"error": (RED, FG, ICON["fail"]), "ok": (GREEN, DARK, ICON["ok"])}
    SLIDE_MS, SLIDE_STEPS = 150, 6

    def __init__(self, parent, text: str, kind: str = "error", *, font, icon_size: int, wrap: int, gap: int = 12,
                 ms: int = 3000, colours: Optional[Tuple[str, str, str]] = None, **kw) -> None:
        bg, fg, icon = colours or self.STYLES.get(kind, self.STYLES["error"])
        kw.setdefault("bg", bg)
        super().__init__(parent, **kw)
        self._timers: List[str] = []
        self._gap = int(gap)
        padx, pady = int(icon_size * 0.6), int(icon_size * 0.25)
        self._photo = _photo(self, emoji_image(icon, int(icon_size)))
        tk.Label(self, image=self._photo, bg=bg).pack(side="left", padx=(padx, 0), pady=pady)
        text_px = max(0, int(wrap) - icon_size - 2 * padx)
        tk.Label(self, text=text, font=font, fg=fg, bg=bg, justify="left", wraplength=text_px).pack(
            side="left", padx=padx, pady=pady)
        self.update_idletasks()                    # the wrapped height is only final after the idle pass
        self._travel = self.winfo_reqheight()      # exactly one toast height: fully hidden behind the bar
        self.place(relx=0.5, rely=1.0, anchor="s", y=self._travel)
        self._slide(self._travel, self._gap, lambda: self._after(int(ms), self._leave))

    def close(self) -> None:
        """Remove the toast now."""
        if self.winfo_exists():
            self.destroy()

    def _after(self, ms: int, fn: Callable[[], None]) -> None:
        self._timers.append(self.after(ms, fn))

    def _slide(self, frm: int, to: int, then: Callable[[], None]) -> None:
        """Move from ``frm`` to ``to`` px above the parent's bottom edge in a few steps, then call ``then``."""
        for i in range(1, self.SLIDE_STEPS + 1):
            dist = frm + (to - frm) * i / self.SLIDE_STEPS
            self._after(round(i * self.SLIDE_MS / self.SLIDE_STEPS), lambda dist=dist: self.place_configure(y=-round(dist)))
        self._after(self.SLIDE_MS + 1, then)

    def _leave(self) -> None:
        self._slide(self._gap, self._travel, self.destroy)

    def destroy(self) -> None:
        for timer in self._timers:      # no timer may fire after the toast is gone
            try:
                self.after_cancel(timer)
            except tk.TclError:
                pass
        self._timers = []
        super().destroy()


class HelperBand(tk.Frame):
    """Thin blue band across the top of helper-only screens: "🔧 for the helper", then the technical text.

    Nothing here is meant for the patient: raw errors, file names, setup details.
    That is why its text may be small: the type scale allows 0.6·base inside this band only.
    """

    def __init__(self, parent, title: str, detail: str = "", *, font, icon_size: int, font_detail=None,
                 wrap: int = 0, icon: str = ICON["helper"], bg: str = HELPER, fg: str = FG, **kw) -> None:
        kw.setdefault("bg", bg)
        super().__init__(parent, **kw)
        padx = int(icon_size * 0.5)
        self._photo = _photo(self, emoji_image(icon, int(icon_size)))
        tk.Label(self, image=self._photo, bg=bg).pack(side="left", padx=(padx, int(icon_size * 0.3)))
        tk.Label(self, text=title, font=font, fg=fg, bg=bg).pack(side="left")
        self.detail = tk.Label(self, text=detail, font=font_detail or font, fg=fg, bg=bg, justify="left", anchor="w",
                               wraplength=int(wrap))
        self.detail.pack(side="left", fill="x", expand=True, padx=padx)

    def set_detail(self, text: str) -> None:
        self.detail.configure(text=text)


class IconTile(tk.Canvas):
    """Square tile: an emoji icon with a label under it, an optional badge (✅) and sub-label ("38 cm").

    ``set_state`` rings the tile: yellow when focused, green when done (with the badge).
    Clicking calls ``command``. A tile never takes keyboard focus: SPACE and ENTER
    always trigger the screen's main action.
    """

    def __init__(self, parent, icon: str, text: str = "", *, size: int, font, sub: str = "", font_sub=None,
                 badge: str = ICON["ok"], command: Optional[Callable] = None, ring: str = YELLOW, done: str = GREEN,
                 bg: str = PANEL, fg: str = FG, fg_sub: str = MUTED, **kw) -> None:
        kw.setdefault("bg", bg)
        if command:
            kw.setdefault("cursor", "hand2")
        super().__init__(parent, width=int(size), height=int(size), highlightthickness=0, takefocus=0, **kw)
        s = self._size = int(size)
        self._ring_px = max(3, s // 40)
        self._ring, self._done, self._badge, self._command = ring, done, badge, command
        self._icon, self._text, self._sub = icon, text, sub
        self._font_sub = font_sub or font
        self._icon_photos: dict = {}
        r, wrap = self._ring_px, s - 2 * max(6, s // 16)
        self.ring_item = self.create_rectangle(r / 2, r / 2, s - r / 2, s - r / 2, outline=bg, width=r)
        self.badge_back = self.create_oval(0, 0, 0, 0, fill=bg, outline=bg, state="hidden")
        self.icon_item = self.create_image(s / 2, s / 2)
        self.badge_item = self.create_image(0, 0, anchor="se", state="hidden")
        self.text_item = self.create_text(s / 2, 0, text=text, font=font, fill=fg, width=wrap, justify="center",
                                          anchor="s")
        self.sub_item = self.create_text(s / 2, 0, font=font_sub or font, fill=fg_sub, width=wrap, justify="center",
                                         anchor="s")
        self.bind("<ButtonRelease-1>", self._released)
        self._layout()
        self.set_state("idle")

    def set_state(self, state: str) -> None:
        """``"idle"``, ``"focused"`` (yellow ring) or ``"done"`` (green ring and the badge)."""
        self.state = state
        self.itemconfigure(self.ring_item, outline={"focused": self._ring, "done": self._done}.get(state, self["bg"]))
        shown = "normal" if state == "done" and self._badge else "hidden"
        for item in (self.badge_back, self.badge_item):
            self.itemconfigure(item, state=shown)

    def set_text(self, text: str) -> None:
        self._text = text
        self.itemconfigure(self.text_item, text=text)
        self._layout()

    def set_sub(self, sub: str) -> None:
        """Small line under the label (e.g. "38 cm"); empty hides it."""
        self._sub = sub
        self._layout()

    def set_badge(self, badge: str) -> None:
        """Emoji shown at the corner of the icon while the tile is done; empty hides it."""
        self._badge = badge
        self._layout()
        self.set_state(self.state)

    def invoke(self) -> None:
        """Same as clicking the tile."""
        if self._command is not None:
            self._command()

    def _released(self, event) -> None:
        """Tk button behaviour: a click counts when the pointer is still on the tile at release."""
        if 0 <= event.x < self._size and 0 <= event.y < self._size:
            self.invoke()

    def _height(self, item: int) -> int:
        box = self.bbox(item)
        return box[3] - box[1] if box else 0

    def _layout(self) -> None:
        """Stack sub-label, label and icon from the bottom up; the icon takes what is left, at most 55 % of the tile."""
        s, r, gap = self._size, self._ring_px, max(4, self._size // 30)
        y = s - r - gap                               # the text block stands on this line
        has_sub = bool(self._sub)
        self.itemconfigure(self.sub_item, text=self._sub if has_sub else "", state="normal" if has_sub else "hidden")
        if has_sub:
            self.coords(self.sub_item, s / 2, y)
            y -= self._height(self.sub_item) + gap
        if self._text:
            self.coords(self.text_item, s / 2, y)
            y -= self._height(self.text_item) + gap
        top = r + gap
        icon_px = max(0, min(int(s * 0.55), y - top))
        cx, cy = s / 2, (top + y) / 2
        self.coords(self.icon_item, cx, cy)
        if icon_px:
            self.itemconfigure(self.icon_item, image=self._icon_photo(self._icon, icon_px))
        badge_px = max(10, icon_px // 2)
        bx, by = cx + icon_px / 2, cy + icon_px / 2    # bottom-right corner of the icon
        self.coords(self.badge_back, bx - badge_px, by - badge_px, bx, by)
        self.coords(self.badge_item, bx, by)
        if self._badge:
            self.itemconfigure(self.badge_item, image=self._icon_photo(self._badge, badge_px))

    def _icon_photo(self, emoji: str, px: int) -> ImageTk.PhotoImage:
        """The emoji at ``px`` px, made once per size and kept for the life of the tile."""
        key = (emoji, px)
        if key not in self._icon_photos:
            self._icon_photos[key] = _photo(self, emoji_image(emoji, px))
        return self._icon_photos[key]


class ProgressRing(tk.Canvas):
    """Circular progress: a dark ring with a yellow arc for ``progress`` (0..1) and the seconds left in the middle.

    The screen feeds the progress in (e.g. from ``LiveFrame.progress``); the ring keeps no timer.
    """

    def __init__(self, parent, *, size: int, font, seconds: float = 0.0, track: str = SECONDARY, fill: str = YELLOW,
                 fg: str = FG, **kw) -> None:
        """:param seconds: length of the wait, shown as whole seconds left in the middle."""
        kw.setdefault("bg", BG)
        super().__init__(parent, width=int(size), height=int(size), highlightthickness=0, **kw)
        self._seconds = float(seconds)
        w = max(4, int(size) // 10)
        box = (w / 2, w / 2, int(size) - w / 2, int(size) - w / 2)
        self.create_arc(*box, style="arc", start=90, extent=-359.9, outline=track, width=w)
        self.arc_item = self.create_arc(*box, style="arc", start=90, extent=0, outline=fill, width=w, state="hidden")
        self.text_item = self.create_text(int(size) / 2, int(size) / 2, text="", font=font, fill=fg, state="hidden")

    def set_progress(self, progress: Optional[float], text: Optional[str] = None) -> None:
        """Show ``progress`` (0..1; None = nothing to show) and ``text``, or the seconds left, in the middle."""
        if progress is None:
            self.itemconfigure(self.arc_item, state="hidden")
            self.itemconfigure(self.text_item, state="hidden")
            return
        p = min(max(float(progress), 0.0), 1.0)
        self.itemconfigure(self.arc_item, state="normal" if p > 0 else "hidden", extent=-359.9 * p)
        left = max(0, math.ceil(self._seconds * (1 - p) - 1e-9))
        self.itemconfigure(self.text_item, state="normal", text=text if text is not None else str(left))


class Countdown:
    """3-2-1 in Display size over a live view: ``start()`` shows one number per second, then calls ``done``.

    The numbers are drawn on top of the live view's canvas. ``on_tick(n)`` is called
    with each number, e.g. to say it aloud. ``cancel()`` stops early; the countdown
    also stops by itself when the canvas is destroyed, i.e. when the screen changes.
    """

    def __init__(self, canvas: tk.Canvas, *, font, seconds: int = 3, step_ms: int = 1000, disc: str = BG,
                 fg: str = FG) -> None:
        self._c, self._step_ms, self._seconds = canvas, int(step_ms), int(seconds)
        self._timer: Optional[str] = None
        line = int(canvas.tk.call("font", "metrics", font, "-linespace"))
        self._r = 0.8 * max(line, int(canvas.tk.call("font", "measure", font, "0")))
        self.disc = canvas.create_oval(0, 0, 0, 0, fill=disc, outline=disc, state="hidden")
        self.text = canvas.create_text(0, 0, text="", font=font, fill=fg, state="hidden")
        canvas.bind("<Destroy>", self._on_destroy, add="+")

    def start(self, on_done: Callable[[], None], on_tick: Optional[Callable[[int], None]] = None) -> None:
        """Begin at ``seconds``; ``on_done`` runs after the last number has shown for a whole step."""
        self.cancel()
        self._tick(self._seconds, on_done, on_tick)

    def cancel(self) -> None:
        """Stop now; ``on_done`` will not run."""
        self._cancel_timer()
        self._hide()

    def _cancel_timer(self) -> None:
        if self._timer is not None:
            try:
                self._c.after_cancel(self._timer)
            except tk.TclError:
                pass
            self._timer = None

    def _hide(self) -> None:
        for item in (self.disc, self.text):
            self._c.itemconfigure(item, state="hidden")

    def _tick(self, n: int, on_done: Callable[[], None], on_tick: Optional[Callable[[int], None]]) -> None:
        if n < 1:
            self._timer = None
            self._hide()
            on_done()
            return
        self._show(n)
        if on_tick is not None:
            on_tick(n)
        self._timer = self._c.after(self._step_ms, self._tick, n - 1, on_done, on_tick)

    def _show(self, n: int) -> None:
        c = self._c
        w, h = c.winfo_width(), c.winfo_height()
        if w <= 1:                                     # not on screen yet: use the configured size
            w, h = float(c["width"]), float(c["height"])
        r = self._r
        c.coords(self.disc, w / 2 - r, h / 2 - r, w / 2 + r, h / 2 + r)
        c.coords(self.text, w / 2, h / 2)
        c.itemconfigure(self.text, text=str(n))
        for item in (self.disc, self.text):
            c.itemconfigure(item, state="normal")
            c.tag_raise(item)

    def _on_destroy(self, event) -> None:
        if event.widget is self._c:                   # the items are gone with the canvas: only stop the timer
            self._cancel_timer()


# Re-exported so screen modules can import colours from one place.
__all__ = ["Countdown", "HelperBand", "IconTile", "InstructionBanner", "LiveView", "ProgressRing", "StepBar", "Toast",
           "BG", "FG", "GREEN", "MUTED", "PANEL", "RED", "YELLOW"]
