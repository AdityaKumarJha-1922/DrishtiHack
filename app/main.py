"""Nayan Mitra patient app (Tkinter + OpenCV, fully offline).

Flow:  language -> camera setup (A4) -> zero reference -> task loop
       -> near test -> far test -> card (lens map + SMS copy).

Every step is a big button or a key; nothing needs typing:
    SPACE / ENTER  main button (STOP during a focus trial)
    ESC            back            R  repeat the spoken prompt
    F11            full screen     Ctrl+Q  quit     (Mac: Ctrl+Cmd+F, Cmd+Q)

Run:  .venv\\Scripts\\python.exe -m app            (live camera)
      .venv\\Scripts\\python.exe -m app --demo     (replay app/demo/demo_session.json)
"""
from __future__ import annotations

import argparse
import gc
import math
import os
import sys
import threading
import time
import tkinter as tk
from collections import Counter
from pathlib import Path
from tkinter import messagebox
from typing import Callable, Dict, List, Optional

import cv2
import numpy as np
from PIL import Image, ImageTk

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.camera import default_data_dir, focal_from_a4, make_calibration, save_calibration  # noqa: E402
from core.capture import Session, TaskResult  # noqa: E402
from core.focus_tests import (  # noqa: E402
    N_TRIALS, CombinedStopSignal, KeyStopSignal, PointTrial, VoskStopSignal, build_focus_profile, write_to_session,
)
from core.report import write_report  # noqa: E402

from app.i18n import REFERENCE_CODE, Language, Translator, available_languages  # noqa: E402
from app.icons import ICON, TASKS, emoji_image, task_emoji  # noqa: E402
from app.tts import SilentSpeaker, Speaker  # noqa: E402
from app.worker import BaseWorker, DemoWorker, JobError, LiveFrame, LiveWorker  # noqa: E402

DEMO_SESSION = ROOT / "app" / "demo" / "demo_session.json"

# High-contrast palette: white on black, yellow main action, green/red states.
BG, FG, MUTED, PANEL = "#000000", "#FFFFFF", "#C8C8C8", "#1E1E1E"
YELLOW, GREEN, RED, BLUE = "#FFD400", "#00C853", "#FF3B30", "#4FC3F7"
UI_FONT = "Helvetica Neue" if sys.platform == "darwin" else "Segoe UI"
STEPS = 6
FAR_START_MAX_CM = 55.0
A4_STABLE_FRAMES = 20
A4_STABLE_SPREAD = 0.015


# --------------------------------------------------------------------------
# Live camera view
# --------------------------------------------------------------------------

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
# App
# --------------------------------------------------------------------------

class NayanApp:
    def __init__(self, root: tk.Tk, worker: BaseWorker, speaker, *, camera_index: int = 0,
                 out_dir: Optional[str] = None, size: Optional[tuple] = None, fullscreen: bool = True,
                 voice_stop: bool = True, demo_source: str = "") -> None:
        self.root = root
        self.worker = worker
        self.speaker = speaker
        self.camera_index = camera_index
        self.out_dir = out_dir or default_data_dir()
        self.demo_source = demo_source
        self.use_voice_stop = voice_stop and not worker.demo
        self.languages = available_languages()
        self.english = next(l for l in self.languages if l.code == REFERENCE_CODE)
        self.lang: Language = self.english
        self.t = Translator(self.english, self.english)

        self.session: Optional[Session] = None
        self.tasks: Dict[str, TaskResult] = {}
        self.trials: Dict[str, List[PointTrial]] = {"near": [], "far": []}
        self.stop_key = KeyStopSignal()
        self.voice_stop = None
        self.voice_status = ""
        self.result: Dict[str, str] = {}

        self.live: Optional[LiveView] = None
        self.on_live: Optional[Callable[[LiveFrame], None]] = None
        self.primary_cmd: Optional[Callable] = None
        self.back_cmd: Optional[Callable] = None
        self.current_say = ""
        self._screen = 0
        self._jobs: Dict[str, tuple] = {}
        self._last_seq = -1
        self._images: list = []
        self.screen_name = ""

        if size is None:
            size = (root.winfo_screenwidth(), root.winfo_screenheight())
        self.W, self.H = size
        self.base = max(16, round(self.H / 34))
        root.configure(bg=BG)
        root.title("Nayan Mitra")
        if fullscreen:
            root.attributes("-fullscreen", True)
        else:
            root.geometry(f"{self.W}x{self.H}+20+20")
        # Warm up neural voices (Piper) and the first prompts while the language screen shows.
        self.speaker.preload([l.tts for l in self.languages],
                             [l.strings.get(k, "") for l in self.languages for k in ("calib_have_say", "zero_say")])
        self._build_chrome()
        self._bind_keys()
        root.protocol("WM_DELETE_WINDOW", self.quit)
        # Tk objects must only be freed on this (the Tk) thread. Automatic garbage
        # collection can run on any thread (camera, speech, report), so it is
        # switched off and cycles are collected here every 2 s instead.
        gc.disable()
        self.root.after(2000, self._gc_tick)
        self.root.after(15, self._poll)
        self.show_language()

    # -- fonts and widgets ----------------------------------------------------
    def font(self, scale: float = 1.0, bold: bool = False, family: Optional[str] = None):
        return (family or self.t.font, -int(self.base * scale), "bold" if bold else "normal")

    def photo(self, emoji: str, size: int, badge: str = "") -> ImageTk.PhotoImage:
        img = ImageTk.PhotoImage(emoji_image(emoji, int(size), badge))
        self._images.append(img)
        return img

    def button(self, parent, text: str, cmd: Callable, kind: str = "primary", icon: str = "",
               scale: float = 1.25, icon_size: Optional[int] = None, compound: str = "left", **kw) -> tk.Button:
        colours = {"primary": (YELLOW, "#000000"), "secondary": ("#333333", FG), "stop": (RED, FG),
                   "ok": (GREEN, "#000000")}[kind]
        b = tk.Button(parent, text=text, command=cmd, font=self.font(scale, bold=True), bg=colours[0],
                      fg=colours[1], activebackground=FG, activeforeground="#000000", relief="flat", bd=0,
                      padx=int(self.base * 0.9), pady=int(self.base * 0.45), takefocus=0, cursor="hand2", **kw)
        if icon:
            b.configure(image=self.photo(icon, icon_size or self.base * scale * 1.5), compound=compound)
        return b

    def label(self, parent, text: str, scale: float = 1.0, bold: bool = False, fg: str = FG, wrap: int = 0,
              **kw) -> tk.Label:
        return tk.Label(parent, text=text, font=self.font(scale, bold), fg=fg, bg=BG,
                        wraplength=wrap or int(self.W * 0.9), justify="center", **kw)

    def _build_chrome(self) -> None:
        self.top = tk.Frame(self.root, bg=BG)
        self.top.pack(side="top", fill="x", padx=int(self.base * 0.6), pady=(int(self.base * 0.4), 0))
        self.title_lbl = tk.Label(self.top, bg=BG, fg=FG, anchor="w")
        self.title_lbl.pack(side="left")
        self.badge_lbl = tk.Label(self.top, bg=YELLOW, fg="#000000")
        self.steps_lbl = tk.Label(self.top, bg=BG, fg=MUTED)
        self.steps_lbl.place(relx=0.5, rely=0.5, anchor="center")
        self.quit_btn = tk.Button(self.top, text="✕", command=self.quit, bg=BG, fg=MUTED, relief="flat", bd=0,
                                  activebackground=RED, takefocus=0, font=(UI_FONT, -int(self.base * 0.9)))
        self.quit_btn.pack(side="right")
        self._speaker_icon = ImageTk.PhotoImage(emoji_image(ICON["speaker"], int(self.base * 1.3)))
        self.repeat_btn = tk.Button(self.top, command=self.repeat, bg="#333333", fg=FG, relief="flat", bd=0,
                                    activebackground=FG, takefocus=0, compound="left", cursor="hand2",
                                    image=self._speaker_icon, padx=12, pady=4)
        self.repeat_btn.pack(side="right", padx=int(self.base * 0.5))
        self.status_lbl = tk.Label(self.root, bg=BG, fg=MUTED)
        self.status_lbl.pack(side="top", fill="x")
        self.bottom = tk.Frame(self.root, bg=BG)
        self.bottom.pack(side="bottom", fill="x", padx=int(self.base * 0.8), pady=int(self.base * 0.6))
        self.content = tk.Frame(self.root, bg=BG)
        self.content.pack(side="top", fill="both", expand=True)
        self._refresh_chrome()

    def _refresh_chrome(self, step: int = 0) -> None:
        self.title_lbl.configure(text=self.t("app_title"), font=self.font(1.1, True))
        if self.worker.demo:
            self.badge_lbl.configure(text=f" {self.t('demo_badge')} ", font=self.font(0.8, True))
            self.badge_lbl.pack(side="left", padx=int(self.base * 0.6))
        dots = "  ".join("●" if i < step else "○" for i in range(STEPS)) if step else ""
        self.steps_lbl.configure(text=dots, font=(UI_FONT, -int(self.base * 0.9)))
        self.repeat_btn.configure(text=" " + self.t("btn_repeat"), font=self.font(0.8, True))
        self.status_lbl.configure(text=self.voice_status, font=self.font(0.6))

    def _bind_keys(self) -> None:
        r = self.root
        r.bind("<space>", lambda e: self._key_primary())
        r.bind("<Return>", lambda e: self._key_primary())
        r.bind("<Escape>", lambda e: self.back_cmd and self.back_cmd())
        r.bind("<KeyPress-r>", lambda e: self.repeat())
        r.bind("<F11>", lambda e: r.attributes("-fullscreen", not r.attributes("-fullscreen")))
        r.bind("<Control-q>", lambda e: self.quit())
        if sys.platform == "darwin":  # Mac conventions: Cmd+Q quits, Ctrl+Cmd+F toggles full screen
            r.bind("<Command-q>", lambda e: self.quit())
            r.bind("<Control-Command-f>", lambda e: r.attributes("-fullscreen", not r.attributes("-fullscreen")))
            r.createcommand("tk::mac::Quit", self.quit)

    def _gc_tick(self) -> None:
        gc.collect()
        self.root.after(2000, self._gc_tick)

    def _key_primary(self) -> None:
        if self.primary_cmd is not None:
            self.primary_cmd()

    # -- screens: plumbing ----------------------------------------------------
    def new_screen(self, name: str, step: int, title: str = "", body: str = "", say: str = "") -> tk.Frame:
        self._screen += 1
        self.screen_name = name
        for w in self.content.winfo_children():
            w.destroy()
        for w in self.bottom.winfo_children():
            w.destroy()
        self._images = []  # images of the previous screen are no longer shown
        self.live, self.on_live, self.primary_cmd, self.back_cmd = None, None, None, None
        self._refresh_chrome(step)
        if title:
            self.label(self.content, title, 1.55, True).pack(pady=(int(self.base * 0.3), int(self.base * 0.2)))
        if body:
            self.body_lbl = self.label(self.content, body, 1.0, fg=MUTED)
            self.body_lbl.pack(pady=(0, int(self.base * 0.4)))
        self.prompt(say or body)
        return self.content

    def prompt(self, text: str) -> None:
        self.current_say = text
        if text:
            self.speaker.say(text)

    def repeat(self) -> None:
        if self.current_say:
            self.speaker.say(self.current_say)

    def actions(self, primary: Optional[tuple] = None, back: Optional[Callable] = None,
                extras: tuple = ()) -> None:
        """Bottom bar: back (left), extras (middle), primary (right). primary = (text, cmd, kind, icon)."""
        for w in self.bottom.winfo_children():
            w.destroy()
        self.back_cmd = back
        if back is not None:
            self.button(self.bottom, " " + self.t("btn_back"), back, "secondary", ICON["back"]).pack(side="left")
        if primary is not None:
            text, cmd, kind, icon = (tuple(primary) + ("primary", ""))[:4]
            self.primary_cmd = cmd
            self.button(self.bottom, " " + text, cmd, kind, icon, scale=1.45).pack(side="right")
        else:
            self.primary_cmd = None
        for text, cmd, icon in extras:
            self.button(self.bottom, " " + text, cmd, "secondary", icon).pack(side="right", padx=int(self.base * 0.6))

    def live_view(self, parent, width_frac: float, height_frac: float) -> LiveView:
        avail_h = self.H * height_frac
        w = min(self.W * width_frac, avail_h * 16 / 9)
        lv = LiveView(parent, w, w * 9 / 16, self.font(3.2, True, UI_FONT), self.font(1.0, True))
        self.live = lv
        self._last_seq = -1
        return lv

    def run_job(self, name: str, callback: Callable, *args) -> None:
        self._jobs[name] = (self._screen, callback)
        self.worker.submit(name, *args)

    def _poll(self) -> None:
        try:
            if self.screen_name != "language" and not self.speaker.pending:
                status = "" if self.speaker.speaks else self.t("voice_missing", language=self.lang.name)
                if status != self.voice_status:
                    self.voice_status = status
                    self.status_lbl.configure(text=status, font=self.font(0.6))
            lf = self.worker.latest()
            if lf is not None and self.live is not None and lf.seq != self._last_seq:
                self._last_seq = lf.seq
                self.live.show(lf)
                if self.on_live is not None:
                    self.on_live(lf)
            while True:
                try:
                    name, ok, value = self.worker.done.get_nowait()
                except Exception:
                    break
                token, cb = self._jobs.pop(name, (None, None))
                if cb is not None and token == self._screen:
                    cb(ok, value)
        finally:
            self.root.after(15, self._poll)

    def later(self, ms: int, fn: Callable) -> None:
        """Run ``fn`` after ``ms`` only if the screen has not changed meanwhile."""
        token = self._screen
        self.root.after(ms, lambda: fn() if token == self._screen else None)

    # -- 1. language ----------------------------------------------------------
    def show_language(self) -> None:
        f = self.new_screen("language", 1)
        titles = "   ·   ".join(l.strings.get("lang_title", "") for l in self.languages)
        tk.Label(f, image=self.photo(ICON["language"], self.base * 4), bg=BG).pack(pady=(self.base, 0))
        row = tk.Frame(f, bg=BG)
        for lang in self.languages:
            tk.Label(row, text=lang.strings.get("lang_title", ""), font=(lang.font, -int(self.base * 1.2), "bold"),
                     fg=FG, bg=BG).pack(side="left", padx=self.base)
        row.pack(pady=self.base)
        buttons = tk.Frame(f, bg=BG)
        buttons.pack(pady=self.base)
        for lang in self.languages:
            b = tk.Button(buttons, text=lang.name, command=lambda l=lang: self.choose_language(l),
                          font=(lang.font, -int(self.base * 2.4), "bold"), bg=YELLOW, fg="#000000",
                          activebackground=FG, relief="flat", bd=0, takefocus=0, cursor="hand2",
                          padx=int(self.base * 2), pady=int(self.base * 0.8))
            b.pack(side="left", padx=self.base)
        self.actions()
        self.current_say = titles

    def choose_language(self, lang: Language) -> None:
        self.lang = lang
        self.t = Translator(lang, self.english)
        self.speaker.set_language(lang.tts, wait=False)   # never freeze the screen on a voice switch
        self.voice_status = ""
        self.show_camera()

    # -- 2. camera setup ------------------------------------------------------
    def show_camera(self) -> None:
        w = self.worker
        if w.error:
            f = self.new_screen("camera_error", 2, self.t("camera_error"), say=self.t("camera_error"))
            tk.Label(f, image=self.photo(ICON["camera"], self.base * 5, "❌"), bg=BG).pack(pady=self.base)
            self.label(f, w.error, 0.6, fg=MUTED).pack()
            extras = ((self.t("btn_demo"), self.start_demo, ICON["demo"]),) if DEMO_SESSION.is_file() else ()
            self.actions((self.t("btn_retry"), self.restart_camera, "primary", ICON["camera"]),
                         back=self.show_language, extras=extras)
            return
        if not w.ready:
            if self.screen_name != "camera_wait":
                f = self.new_screen("camera_wait", 2, self.t("starting_camera"))
                tk.Label(f, image=self.photo(ICON["camera"], self.base * 5), bg=BG).pack(pady=self.base)
                self.actions(back=self.show_language)
            self.later(250, self.show_camera)
            return
        if w.demo:
            f = self.new_screen("camera_demo", 2, self.t("calib_title"), self.t("calib_demo"))
            tk.Label(f, image=self.photo(ICON["camera"], self.base * 5, "✅"), bg=BG).pack(pady=self.base)
            self.actions((self.t("btn_next"), self.show_zero, "primary", ICON["next"]), back=self.show_language)
        elif w.cam is not None:
            f = self.new_screen("camera_have", 2, self.t("calib_title"), self.t("calib_have"), self.t("calib_have_say"))
            tk.Label(f, image=self.photo(ICON["camera"], self.base * 5, "✅"), bg=BG).pack(pady=self.base)
            self.actions((self.t("calib_use"), self.show_zero, "primary", ICON["ok"]), back=self.show_language,
                         extras=((self.t("calib_redo"), self.show_a4_distance, ICON["sheet"]),))
        else:
            self.show_a4_distance()

    def restart_camera(self) -> None:
        self.worker.stop()
        self.worker = LiveWorker(self.camera_index).start()
        self.show_camera()

    def start_demo(self) -> None:
        self.worker.stop()
        self.worker = DemoWorker(Session.load(str(DEMO_SESSION))).start()
        self.demo_source = str(DEMO_SESSION)
        self.use_voice_stop = False
        self.show_camera()

    def show_a4_distance(self) -> None:
        f = self.new_screen("a4_distance", 2, self.t("calib_title"), self.t("calib_distance_q"))
        tk.Label(f, image=self.photo(ICON["sheet"], self.base * 4), bg=BG).pack(pady=self.base)
        row = tk.Frame(f, bg=BG)
        row.pack(pady=self.base)
        for cm in (30, 40, 50):
            self.button(row, self.t("distance_cm", cm=cm), lambda c=cm: self.show_a4(c), "primary",
                        scale=2.0).pack(side="left", padx=self.base)
        self.actions(back=self.show_camera)

    def show_a4(self, cm: int) -> None:
        self.worker.mode = "a4"
        f = self.new_screen("a4", 2, self.t("calib_title"), self.t("calib_body", cm=cm), self.t("calib_say", cm=cm))
        lv = self.live_view(f, 0.8, 0.55)
        lv.canvas.pack()
        hist: List[float] = []

        def on_live(lf: LiveFrame) -> None:
            lv.canvas.itemconfigure(lv.border, outline=GREEN if lf.a4 is not None else RED)  # sheet, not face
            if lf.a4 is None:
                hist.clear()
                lv.show_quad(None, lf.size)
                lv.set_text(self.t("calib_notfound"), RED)
                return
            px, quad = lf.a4
            lv.show_quad(quad, lf.size)
            lv.set_text(self.t("calib_found"), GREEN)
            hist.append(px)
            recent = hist[-A4_STABLE_FRAMES:]
            if len(recent) == A4_STABLE_FRAMES:
                med = float(np.median(recent))
                if (max(recent) - min(recent)) / med < A4_STABLE_SPREAD:
                    self.accept_a4(med, cm, "a4_auto")

        self.on_live = on_live

        def back():
            self.worker.mode = "preview"
            self.show_a4_distance()

        self.actions(back=back, extras=((self.t("calib_manual"), lambda: self.manual_a4(cm), ICON["sheet"]),))

    def manual_a4(self, cm: int) -> None:
        """Freeze the frame; the helper taps both ends of the 297 mm edge."""
        lv = self.live
        if lv is None or lv.last is None or lv.last.image is None:
            return
        frozen = lv.last
        self.on_live = None
        self.live = None  # stop updating the canvas; keep it on screen
        lv.show(frozen)
        lv.show_quad(None, frozen.size)
        lv.set_text(self.t("calib_manual_body"), YELLOW)
        self.body_lbl.configure(text=self.t("calib_manual_body"))
        self.prompt(self.t("calib_manual_body"))
        pts: List[tuple] = []

        def click(event):
            if len(pts) == 2:
                pts.clear()
                lv.clear_marks()
            pts.append(lv.to_image(event.x, event.y, frozen.size))
            lv.mark(event.x, event.y)
            if len(pts) == 2:
                px = float(np.hypot(pts[0][0] - pts[1][0], pts[0][1] - pts[1][1]))
                if px > 20:
                    self.actions((self.t("btn_ok"), lambda: self.accept_a4(px, cm, "a4_manual"), "primary", ICON["ok"]),
                                 back=lambda: self.show_a4(cm))

        lv.canvas.bind("<Button-1>", click)
        self.actions(back=lambda: self.show_a4(cm))

    def accept_a4(self, px: float, cm: int, method: str) -> None:
        w, h = self.worker.size
        cam = make_calibration(self.camera_index, w, h, focal_from_a4(px, cm * 10.0), method=method,
                               a4_px=px, a4_distance_mm=cm * 10.0)
        save_calibration(cam)
        self.worker.cam = cam
        self.worker.mode = "preview"
        f = self.new_screen("a4_ok", 2, self.t("calib_ok"))
        tk.Label(f, image=self.photo(ICON["ok"], self.base * 5), bg=BG).pack(pady=self.base)
        self.label(f, f"f = {cam.f_px:.0f} px  ({px:.0f} px @ {cm} cm)", 0.7, fg=MUTED).pack()
        self.actions((self.t("btn_next"), self.show_zero, "primary", ICON["next"]), back=self.show_a4_distance)
        self.later(1800, self.show_zero)

    # -- 3. zero reference ----------------------------------------------------
    def show_zero(self) -> None:
        f = self.new_screen("zero", 3, self.t("zero_title"), self.t("zero_body"), self.t("zero_say"))
        row = tk.Frame(f, bg=BG)
        row.pack()
        tk.Label(row, image=self.photo(ICON["glasses"], self.base * 4, "❌"), bg=BG).pack(side="left", padx=self.base)
        lv = self.live_view(row, 0.62, 0.52)
        lv.canvas.pack(side="left")
        self.actions((self.t("btn_start"), self.start_zero, "primary", ICON["eye"]), back=self.show_camera)

    def start_zero(self) -> None:
        if self.worker.busy:
            return
        self.live.set_text(self.t("zero_hold"), YELLOW)
        self.actions()
        self.run_job("zero", self.done_zero)

    def done_zero(self, ok: bool, value) -> None:
        if not ok:
            self.live.set_text(self.t("zero_fail"), RED)
            self.prompt(self.t("zero_fail"))
            self.actions((self.t("btn_retry"), self.start_zero, "primary", ICON["eye"]), back=self.show_camera)
            return
        self.worker.person = value
        self.session = Session(camera=self.worker.cam, person=value)
        self.tasks.clear()
        self.trials = {"near": [], "far": []}
        f = self.new_screen("zero_ok", 3, self.t("zero_ok"))
        tk.Label(f, image=self.photo(ICON["ok"], self.base * 6), bg=BG).pack(pady=self.base)
        self.actions((self.t("btn_next"), self.show_tasks, "primary", ICON["next"]))
        self.later(1500, self.show_tasks)

    # -- 4. tasks -------------------------------------------------------------
    def task_ids(self) -> List[str]:
        if isinstance(self.worker, DemoWorker):
            return list(dict.fromkeys(self.worker.task_ids()))
        return [tid for tid, _ in TASKS]

    def task_label(self, task_id: str) -> str:
        text = self.t(f"task_{task_id}")
        return task_id if text == f"task_{task_id}" else text

    def show_tasks(self) -> None:
        f = self.new_screen("tasks", 4, self.t("tasks_title"), say=self.t("tasks_say"))
        grid = tk.Frame(f, bg=BG)
        grid.pack(pady=self.base * 0.5)
        ids = self.task_ids()
        cols = 4 if len(ids) > 3 else max(len(ids), 1)
        rows = math.ceil(len(ids) / cols)
        icon = min(self.W / (cols * 2.4), (self.H * 0.52) / (rows * 1.6))
        for i, tid in enumerate(ids):
            badge = "✅" if tid in self.tasks else ""
            b = tk.Button(grid, text=self.task_label(tid), image=self.photo(task_emoji(tid), icon, badge),
                          compound="top", command=lambda t=tid: self.show_task_intro(t),
                          font=self.font(1.0, True), bg=PANEL, fg=FG, activebackground=YELLOW,
                          activeforeground="#000000", relief="flat", bd=0, takefocus=0, cursor="hand2",
                          padx=int(self.base * 0.6), pady=int(self.base * 0.3),
                          highlightthickness=4, highlightbackground=GREEN if badge else PANEL)
            b.grid(row=i // cols, column=i % cols, padx=int(self.base * 0.4), pady=int(self.base * 0.4), sticky="nsew")
        self.actions((self.t("btn_done"), self.finish_tasks, "ok", ICON["done"]), back=self.show_zero)

    def finish_tasks(self) -> None:
        if not self.tasks:
            self.prompt(self.t("tasks_need_one"))
            self.body_flash(self.t("tasks_need_one"))
            return
        self.show_focus("near")

    def body_flash(self, text: str) -> None:
        lbl = self.label(self.content, text, 1.1, True, fg=RED)
        lbl.pack()
        self.later(3000, lambda: lbl.winfo_exists() and lbl.destroy())

    def show_task_intro(self, task_id: str) -> None:
        label = self.task_label(task_id)
        f = self.new_screen("task_intro", 4, label, self.t("task_intro_body"), self.t("task_intro_say", task=label))
        row = tk.Frame(f, bg=BG)
        row.pack()
        tk.Label(row, image=self.photo(task_emoji(task_id), self.base * 6), bg=BG).pack(side="left", padx=self.base)
        lv = self.live_view(row, 0.6, 0.5)
        lv.canvas.pack(side="left")
        self.actions((self.t("btn_start"), lambda: self.start_capture(task_id), "primary", ICON["eye"]),
                     back=self.show_tasks)

    def start_capture(self, task_id: str) -> None:
        if self.worker.busy:
            return
        f = self.new_screen("capture", 4, say=self.t("capture_say"))
        top = tk.Frame(f, bg=BG)
        top.pack(pady=(int(self.base * 0.3), 0))
        tk.Label(top, image=self.photo(ICON["up"], self.base * 2.6), bg=BG).pack(side="left")
        self.label(top, self.t("capture_hold"), 1.6, True, fg=YELLOW).pack(side="left", padx=self.base)
        tk.Label(top, image=self.photo(ICON["up"], self.base * 2.6), bg=BG).pack(side="left")
        lv = self.live_view(f, 0.8, 0.62)
        lv.canvas.pack(pady=int(self.base * 0.3))
        lv.set_big("")

        def cancel():
            self.worker.cancel()
            self.show_task_intro(task_id)

        self.actions(back=cancel)
        self.run_job("capture", lambda ok, v: self.done_capture(task_id, ok, v), task_id)

    def done_capture(self, task_id: str, ok: bool, value) -> None:
        if ok and isinstance(value, TaskResult) and value.ok:
            self.tasks[task_id] = value
            f = self.new_screen("capture_ok", 4, self.t("capture_ok"), say=self.t("capture_ok_say"))
            row = tk.Frame(f, bg=BG)
            row.pack(pady=self.base)
            tk.Label(row, image=self.photo(task_emoji(task_id), self.base * 6, "✅"), bg=BG).pack(side="left")
            cm = value.median("distance_mm") / 10.0
            self.label(row, f"{self.task_label(task_id)}\n{self.t('distance_cm', cm=f'{cm:.0f}')}", 1.8, True).pack(
                side="left", padx=self.base * 2)
            self.actions((self.t("btn_next"), self.show_tasks, "primary", ICON["next"]))
            self.later(3500, self.show_tasks)
            return
        reason = self.failure_reason(value)
        text = self.t("capture_fail", reason=reason)
        f = self.new_screen("capture_fail", 4, text)
        tk.Label(f, image=self.photo(task_emoji(task_id), self.base * 6, "❌"), bg=BG).pack(pady=self.base)
        self.actions((self.t("btn_retry"), lambda: self.start_capture(task_id), "primary", ICON["eye"]),
                     back=self.show_tasks)

    def failure_reason(self, value) -> str:
        key = "reason_other"
        if isinstance(value, TaskResult) and value.rejected:
            key = "reason_" + Counter(value.rejected).most_common(1)[0][0]
        elif isinstance(value, JobError):
            key = value.code if value.code.startswith("reason_") else "reason_other"
        text = self.t(key)
        return self.t("reason_other") if text == key else text

    # -- 5. focus tests -------------------------------------------------------
    def ensure_voice_stop(self) -> None:
        """Load the offline keyword spotter in the background (live mode only)."""
        if not self.use_voice_stop or self.voice_stop is not None:
            return
        self.voice_stop = "loading"

        def load():
            sig, _ = VoskStopSignal.create()
            self.voice_stop = sig

        threading.Thread(target=load, daemon=True).start()

    def stop_signal(self) -> CombinedStopSignal:
        voice = self.voice_stop if isinstance(self.voice_stop, VoskStopSignal) else None
        return CombinedStopSignal(voice, self.stop_key)

    def show_focus(self, kind: str) -> None:
        if isinstance(self.worker, DemoWorker) and not self.worker.has_focus_data:
            self.show_card()
            return
        self.ensure_voice_stop()
        n = len(self.trials[kind]) + 1
        title = self.t(f"{kind}_title") + "   ·   " + self.t("trial_counter", n=n, total=N_TRIALS)
        body = self.t(f"{kind}_body")
        f = self.new_screen(f"{kind}_intro", 5, title, body, self.t(f"{kind}_say") if n == 1 else body)
        row = tk.Frame(f, bg=BG)
        row.pack()
        tk.Label(row, image=self.photo(ICON["sheet"], self.base * 4, ICON["near"] if kind == "near" else ICON["far"]),
                 bg=BG).pack(side="left", padx=self.base)
        lv = self.live_view(row, 0.55, 0.42)
        lv.canvas.pack(side="left")
        self.on_live = lambda lf: lv.set_big(self.t("distance_cm", cm=f"{lf.distance_cm:.0f}")
                                             if math.isfinite(lf.distance_cm) else "")
        nxt = (lambda: self.show_focus("far")) if kind == "near" else self.show_card
        back = self.show_tasks if kind == "near" else (lambda: self.show_focus("near"))
        self.actions((self.t("btn_start"), lambda: self.start_trial(kind), "primary", ICON["eye"]), back=back,
                     extras=((self.t("btn_skip"), nxt, ICON["next"]),))

    def start_trial(self, kind: str) -> None:
        if self.worker.busy:
            return
        lf = self.worker.latest()
        if kind == "far" and not self.worker.demo and lf is not None and lf.distance_cm > FAR_START_MAX_CM:
            self.live.set_text(self.t("far_closer"), RED)
            self.prompt(self.t("far_closer"))
            return
        n = len(self.trials[kind]) + 1
        title = self.t(f"{kind}_title") + "   ·   " + self.t("trial_counter", n=n, total=N_TRIALS)
        move = self.t("move_closer" if kind == "near" else "move_away")
        f = self.new_screen(f"{kind}_trial", 5, title, say=move)
        lv = self.live_view(f, 0.7, 0.55)
        lv.canvas.pack()
        lv.set_text(move, YELLOW)
        if isinstance(self.voice_stop, VoskStopSignal):
            self.label(f, self.t("voice_on"), 0.9, fg=MUTED).pack()
        self.on_live = lambda lf: lv.set_big(self.t("distance_cm", cm=f"{lf.distance_cm:.0f}")
                                             if math.isfinite(lf.distance_cm) else "--")

        def cancel():
            self.worker.cancel()
            self.show_focus(kind)

        no_end = "btn_never_clear" if kind == "near" else "btn_still_clear"
        self.actions((self.t("btn_stop"), lambda: self.stop_key.trigger("key"), "stop", ICON["stop"]), back=cancel,
                     extras=((self.t(no_end), self.worker.limit_flag.set, ICON["fail"] if kind == "near" else ICON["ok"]),))
        self.run_job("trial", lambda ok, v: self.done_trial(kind, ok, v), kind, self.stop_signal())

    def done_trial(self, kind: str, ok: bool, value) -> None:
        if ok and isinstance(value, PointTrial) and value.usable:
            self.trials[kind].append(value)
            self.prompt(self.t("trial_good"))
            if len(self.trials[kind]) >= N_TRIALS:
                self.later(600, (lambda: self.show_focus("far")) if kind == "near" else self.show_card)
            else:
                self.later(600, lambda: self.show_focus(kind))
            if self.live is not None:
                self.live.set_text(self.t("trial_good"), GREEN)
            self.actions()
            return
        self.show_focus(kind)
        self.prompt(self.t("trial_retry"))
        self.body_flash(self.t("trial_retry"))

    # -- 6. card --------------------------------------------------------------
    def show_card(self) -> None:
        if isinstance(self.voice_stop, VoskStopSignal):
            self.voice_stop.close()
        self.voice_stop = None
        f = self.new_screen("card_wait", 6, self.t("card_preparing"))
        tk.Label(f, image=self.photo(ICON["card"], self.base * 5), bg=BG).pack(pady=self.base)
        self.actions()
        token = self._screen
        box: dict = {}

        def work():
            try:
                box["paths"] = self.build_outputs()
            except Exception as exc:  # pragma: no cover - shown on screen
                box["error"] = repr(exc)

        th = threading.Thread(target=work, daemon=True)
        th.start()

        def wait():
            if th.is_alive():
                self.root.after(100, wait)
            elif token == self._screen:
                self.display_card(box)

        wait()

    def build_outputs(self) -> Dict[str, str]:
        """Save the session (with focus results) and render the report. Runs off the UI thread."""
        session = self.session or Session(camera=self.worker.cam, person=self.worker.person)
        session.tasks = list(self.tasks.values())
        if self.trials["near"] or self.trials["far"]:
            write_to_session(session, build_focus_profile(self.trials["near"], self.trials["far"], session.tasks))
        session.notes["app"] = {"language": self.lang.code, "demo_replay_of": self.demo_source}
        path = session.save(self.out_dir)
        stem = Path(path).stem
        paths = write_report(session, os.path.join(self.out_dir, "reports"), stem)
        paths["session"] = path
        with open(paths["sms"], encoding="utf-8") as fh:
            paths["sms_text"] = fh.read().strip()
        self.result = paths
        return paths

    def display_card(self, box: dict) -> None:
        if "error" in box:
            f = self.new_screen("card_error", 6, self.t("reason_other"))
            self.label(f, box["error"], 0.6, fg=MUTED).pack()
            self.actions((self.t("btn_retry"), self.show_card, "primary", ICON["card"]), back=self.show_tasks)
            return
        paths = box["paths"]
        f = self.new_screen("card", 6, self.t("card_title"), say=self.t("card_say"))
        body = tk.Frame(f, bg=BG)
        body.pack(fill="both", expand=True, padx=self.base)
        left = tk.Frame(body, bg=BG)
        left.pack(side="left", fill="both", expand=True)
        right = tk.Frame(body, bg=BG)
        right.pack(side="left", fill="y", padx=(self.base, 0))

        img = Image.open(paths["lens_map"]).convert("RGB")
        max_w, max_h = self.W * 0.56, self.H * 0.52
        scale = min(max_w / img.width, max_h / img.height)
        img = img.resize((int(img.width * scale), int(img.height * scale)), Image.LANCZOS)
        ph = ImageTk.PhotoImage(img)
        self._images.append(ph)
        tk.Label(left, image=ph, bg=BG).pack()
        self.label(left, self.t("disclaimer"), 0.9, True, fg=YELLOW).pack(pady=(int(self.base * 0.4), 0))

        self.label(right, self.t("card_sms_label"), 1.0, True, wrap=int(self.W * 0.36)).pack(anchor="w")
        sms = tk.Text(right, height=5, width=26, wrap="char", font=("Consolas", -int(self.base * 0.95), "bold"),
                      bg=PANEL, fg=FG, relief="flat", padx=12, pady=10, insertbackground=FG)
        sms.insert("1.0", paths["sms_text"])
        sms.configure(state="disabled")
        sms.pack(anchor="w", pady=int(self.base * 0.4))
        copied = self.label(right, "", 0.9, True, fg=GREEN)

        def copy():
            self.root.clipboard_clear()
            self.root.clipboard_append(paths["sms_text"])
            self.root.update()
            copied.configure(text="✓ " + self.t("copied"))

        self.button(right, " " + self.t("btn_copy"), copy, "primary", ICON["copy"]).pack(anchor="w", fill="x")
        copied.pack(anchor="w", pady=int(self.base * 0.2))
        self.button(right, " " + self.t("btn_full_card"), lambda: self.full_card(paths["card"]), "secondary",
                    ICON["card"]).pack(anchor="w", fill="x")
        self.label(right, self.t("saved_to", path=Path(paths["session"]).name), 0.55, fg=MUTED,
                   wrap=int(self.W * 0.36)).pack(anchor="w", pady=int(self.base * 0.4))
        self.actions((self.t("btn_new"), self.next_person, "primary", ICON["new"]))

    def full_card(self, path: str) -> None:
        """Scrollable full card in its own window (mouse wheel or drag)."""
        top = tk.Toplevel(self.root, bg=BG)
        top.attributes("-fullscreen", bool(self.root.attributes("-fullscreen")))
        if not self.root.attributes("-fullscreen"):
            top.geometry(f"{self.W}x{self.H}+20+20")
        img = Image.open(path).convert("RGB")
        scale = min(1.0, (self.W * 0.9) / img.width)
        img = img.resize((int(img.width * scale), int(img.height * scale)), Image.LANCZOS)
        ph = ImageTk.PhotoImage(img)
        bar = tk.Frame(top, bg=BG)
        bar.pack(side="bottom", fill="x", pady=int(self.base * 0.5))
        self.button(bar, " " + self.t("btn_back"), top.destroy, "primary", ICON["back"]).pack()
        cv = tk.Canvas(top, bg=BG, highlightthickness=0, scrollregion=(0, 0, img.width, img.height))
        cv.pack(fill="both", expand=True)
        cv.create_image(self.W / 2, 0, image=ph, anchor="n")
        cv.image = ph
        cv.bind("<MouseWheel>", lambda e: cv.yview_scroll(-1 if e.delta > 0 else 1, "units"))
        cv.bind("<ButtonPress-1>", lambda e: cv.scan_mark(0, e.y))
        cv.bind("<B1-Motion>", lambda e: cv.scan_dragto(0, e.y, gain=1))
        top.bind("<Escape>", lambda e: top.destroy())

    def next_person(self) -> None:
        self.worker.person = None
        self.session = None
        self.tasks = {}
        self.trials = {"near": [], "far": []}
        self.result = {}
        if isinstance(self.worker, DemoWorker):
            self.worker._used.clear()
            self.worker._trial_index = {"near": 0, "far": 0}
        self.show_language()

    # -- quit -------------------------------------------------------------------
    def quit(self, confirm: bool = True) -> None:
        if confirm and not messagebox.askyesno("Nayan Mitra", self.t("quit_confirm"), parent=self.root):
            return
        if isinstance(self.voice_stop, VoskStopSignal):
            self.voice_stop.close()
        self.worker.stop()
        self.speaker.close()
        self.live = self.on_live = None
        self._images = []
        self.root.destroy()
        gc.collect()
        gc.enable()


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------

def make_root() -> tk.Tk:
    if sys.platform == "win32":
        try:
            import ctypes

            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    return tk.Tk()


def main(argv: Optional[list] = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--demo", nargs="?", const=str(DEMO_SESSION), default="",
                    help="replay a saved session JSON instead of using the camera (default: app/demo/demo_session.json)")
    ap.add_argument("--camera", type=int, default=0)
    ap.add_argument("--windowed", action="store_true", help="not full screen")
    ap.add_argument("--speed", type=float, default=1.0, help="demo replay speed factor")
    ap.add_argument("--silent", action="store_true", help="no spoken prompts")
    ap.add_argument("--out", default="", help="output folder (default: data/)")
    args = ap.parse_args(argv)

    if args.demo:
        worker: BaseWorker = DemoWorker(Session.load(args.demo), speed=args.speed).start()
    else:
        worker = LiveWorker(args.camera).start()
    speaker = SilentSpeaker() if args.silent else Speaker()
    root = make_root()
    size = (1366, 800) if args.windowed else None
    NayanApp(root, worker, speaker, camera_index=args.camera, out_dir=args.out or None, size=size,
             fullscreen=not args.windowed, demo_source=args.demo)
    root.mainloop()


if __name__ == "__main__":
    main()
