"""Nayan Mitra patient app (Tkinter + OpenCV, fully offline).

Flow:  language -> camera setup (A4) -> zero reference -> task loop
       -> near test -> far test -> card (lens map + SMS copy).

Every step is a big button or a key; nothing needs typing:
    SPACE / ENTER  main button (STOP during a focus trial)
    ESC            back            R  repeat the spoken prompt
    F11            full screen     Ctrl+Q  quit     (Mac: Ctrl+Cmd+F, Cmd+Q)

Run:  .venv\\Scripts\\python.exe -m app            (live camera)
      .venv\\Scripts\\python.exe -m app --demo     (replay app/demo/demo_session.json)

Code layout
    app/main.py         this file: the app shell (window chrome, screen plumbing,
                        polling, keys) and the navigation methods
    app/screens/*.py    the screens, one module per step (see its __init__)
    app/ui/theme.py     colours, fonts, button styles
    app/ui/widgets.py   LiveView and other widgets
    app/config.py       paths and behaviour constants
"""
from __future__ import annotations

import argparse
import gc
import sys
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox
from typing import Callable, Dict, List, Optional

from PIL import ImageTk

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.camera import default_data_dir  # noqa: E402
from core.capture import Session, TaskResult  # noqa: E402
from core.focus_tests import CombinedStopSignal, KeyStopSignal, PointTrial, VoskStopSignal  # noqa: E402

from app.config import DEMO_SESSION, IDLE_RESET_S  # noqa: E402,F401  (DEMO_SESSION re-exported for tools)
from app.i18n import REFERENCE_CODE, Language, Translator, available_languages  # noqa: E402
from app.icons import ICON, emoji_image  # noqa: E402
from app.screens import camera, focus, helper, language, reference, result, tasks  # noqa: E402
from app.tts import SilentSpeaker, Speaker  # noqa: E402
from app.ui.theme import (  # noqa: E402
    BG, BUTTON_COLOURS, DARK, FG, MUTED, RED, SECONDARY, UI_FONT, YELLOW, base_size,
)
from app.ui.coaching import coaching_hint  # noqa: E402
from app.ui.widgets import Countdown, HelperBand, InstructionBanner, LiveView, StepBar, Toast  # noqa: E402
from app.worker import BaseWorker, DemoWorker, LiveFrame, LiveWorker  # noqa: E402

#: The six flow steps of the top bar: icon and translation key each (docs/UI_PLAN.md "Components").
STEP_ICONS = (
    (ICON["language"], "step_language"), (ICON["camera"], "step_camera"), (ICON["eye"], "step_look"),
    (ICON["tasks"], "step_tasks"), (ICON["near"], "step_focus"), (ICON["copy"], "step_result"),
)


class NayanApp:
    """The app shell. Screens live in app/screens; this class owns the window,
    the flow state and the helpers screens use."""

    def __init__(self, root: tk.Tk, worker: BaseWorker, speaker, *, camera_index: int = 0,
                 out_dir: Optional[str] = None, size: Optional[tuple] = None, fullscreen: bool = True,
                 voice_stop: bool = True, demo_source: str = "", countdown_ms: int = 1000) -> None:
        self.root = root
        self.countdown_ms = int(countdown_ms)   # one step of the 3-2-1 countdown (tests use a few ms)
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

        # Flow state (read and written by the screens).
        self.session: Optional[Session] = None
        self.tasks: Dict[str, TaskResult] = {}
        self.trials: Dict[str, List[PointTrial]] = {"near": [], "far": []}
        self.stop_key = KeyStopSignal()
        self.voice_stop = None
        self.voice_status = ""
        self.result: Dict[str, str] = {}

        # Screen state.
        self.live: Optional[LiveView] = None
        self.on_live: Optional[Callable[[LiveFrame], None]] = None
        self.primary_cmd: Optional[Callable] = None
        self.back_cmd: Optional[Callable] = None
        self.current_say = ""
        self._screen = 0
        self._jobs: Dict[str, tuple] = {}
        self._last_seq = -1
        self._images: list = []
        self._timers: Dict[str, str] = {}
        self.screen_name = ""
        self.helper_panel = None            # G6 overlay while open
        self.text_scale = 1.0               # helper panel A- / A+
        self.idle_reset_s = IDLE_RESET_S    # result screen -> language after this long without input
        self._last_input = time.monotonic()
        self._redraw: Optional[tuple] = None   # (screen function, args) of the current screen

        if size is None:
            size = (root.winfo_screenwidth(), root.winfo_screenheight())
        self.W, self.H = size
        self.base = base_size(self.H)
        self._base0 = self.base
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
        self._timers["gc"] = self.root.after(2000, self._gc_tick)
        self._timers["poll"] = self.root.after(15, self._poll)
        self.show_language()

    # -- fonts and widgets ----------------------------------------------------
    def font(self, scale: float = 1.0, bold: bool = False, family: Optional[str] = None):
        return (family or self.t.font, -int(self.base * scale), "bold" if bold else "normal")

    def photo(self, emoji: str, size: int, badge: str = "") -> ImageTk.PhotoImage:
        """Emoji picture as a Tk image, kept alive until the screen changes."""
        return self.keep_image(ImageTk.PhotoImage(emoji_image(emoji, int(size), badge)))

    def keep_image(self, image):
        """Keep a Tk image referenced until the screen changes (Tk does not)."""
        self._images.append(image)
        return image

    def button(self, parent, text: str, cmd: Callable, kind: str = "primary", icon: str = "",
               scale: float = 1.25, icon_size: Optional[int] = None, compound: str = "left", **kw) -> tk.Button:
        colours = BUTTON_COLOURS[kind]
        b = tk.Button(parent, text=text, command=cmd, font=self.font(scale, bold=True), bg=colours[0],
                      fg=colours[1], activebackground=FG, activeforeground=DARK, relief="flat", bd=0,
                      padx=int(self.base * 0.9), pady=int(self.base * 0.45), takefocus=0, cursor="hand2", **kw)
        if icon:
            b.configure(image=self.photo(icon, icon_size or self.base * scale * 1.5), compound=compound)
        return b

    def label(self, parent, text: str, scale: float = 1.0, bold: bool = False, fg: str = FG, wrap: int = 0,
              **kw) -> tk.Label:
        return tk.Label(parent, text=text, font=self.font(scale, bold), fg=fg, bg=BG,
                        wraplength=wrap or int(self.W * 0.9), justify="center", **kw)

    # -- window chrome ----------------------------------------------------------
    def _build_chrome(self) -> None:
        self.top = tk.Frame(self.root, bg=BG)
        self.top.pack(side="top", fill="x", padx=int(self.base * 0.6), pady=(int(self.base * 0.4), 0))
        # Three groups: title+badge left, step bar in the middle (it sizes the bar), repeat+quit right.
        self.left = tk.Frame(self.top, bg=BG)
        self.left.pack(side="left")
        self.title_lbl = tk.Label(self.left, bg=BG, fg=FG, anchor="w")
        self.title_lbl.pack(side="left")
        self.badge_lbl = tk.Label(self.left, bg=YELLOW, fg=DARK)   # packed by _refresh_chrome in demo mode
        self.right = tk.Frame(self.top, bg=BG)
        self.right.pack(side="right")
        self.quit_btn = tk.Button(self.right, text="✕", command=self.quit, bg=BG, fg=MUTED, relief="flat", bd=0,
                                  activebackground=RED, takefocus=0, font=(UI_FONT, -int(self.base * 0.9)))
        self.quit_btn.pack(side="right")
        self._speaker_icon = ImageTk.PhotoImage(emoji_image(ICON["speaker"], int(self.base * 2.0)))
        self.repeat_btn = tk.Button(self.right, command=self.repeat, bg=SECONDARY, fg=FG, relief="flat", bd=0,
                                    activebackground=FG, takefocus=0, compound="left", cursor="hand2",
                                    image=self._speaker_icon, padx=16, pady=int(self.base * 0.12))
        self.repeat_btn.pack(side="right", padx=int(self.base * 0.5))
        self.mid = tk.Frame(self.top, bg=BG)
        self.mid.pack(side="left", expand=True, fill="both")
        self.stepbar = StepBar(self.mid, size=int(self.base * 1.6), font=self.font(0.8),
                               font_current=self.font(0.8, True))
        self.stepbar.pack(expand=True, anchor="center")
        self.status_lbl = tk.Label(self.root, bg=BG, fg=MUTED)   # voice status: shown in the helper panel only
        self._hold = None
        for w in (self.title_lbl, self.left):
            w.bind("<ButtonPress-1>", self._title_press)
            w.bind("<ButtonRelease-1>", self._title_release)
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
        if step:
            self.stepbar.set_steps([(icon, self.t(key)) for icon, key in STEP_ICONS],
                                   font=self.font(0.8), font_current=self.font(0.8, True))
            self.stepbar.set_step(step - 1)
        self.repeat_btn.configure(text=" " + self.t("btn_repeat"), font=self.font(1.0, True))
        self.status_lbl.configure(text=self.voice_status, font=self.font(0.6))

    def _bind_keys(self) -> None:
        r = self.root
        r.bind("<space>", lambda e: self._key_primary())
        r.bind("<Return>", lambda e: self._key_primary())
        r.bind("<Escape>", lambda e: self.back_cmd and self.back_cmd())
        r.bind("<KeyPress-r>", lambda e: self.repeat())
        r.bind("<F11>", lambda e: r.attributes("-fullscreen", not r.attributes("-fullscreen")))
        r.bind("<F2>", lambda e: self.open_helper())
        r.bind_all("<Any-KeyPress>", self._touched, add="+")
        r.bind_all("<Any-ButtonPress>", self._touched, add="+")
        r.bind("<Control-q>", lambda e: self.quit())
        if sys.platform == "darwin":  # Mac conventions: Cmd+Q quits, Ctrl+Cmd+F toggles full screen
            r.bind("<Command-q>", lambda e: self.quit())
            r.bind("<Control-Command-f>", lambda e: r.attributes("-fullscreen", not r.attributes("-fullscreen")))
            r.createcommand("tk::mac::Quit", self.quit)

    def _gc_tick(self) -> None:
        gc.collect()
        self._timers["gc"] = self.root.after(2000, self._gc_tick)

    def _key_primary(self) -> None:
        if self.primary_cmd is not None and self.helper_panel is None:
            self.primary_cmd()

    def _touched(self, event=None) -> None:
        self._last_input = time.monotonic()

    def _title_press(self, event=None) -> None:
        self._hold = self.root.after(2000, self.open_helper)

    def _title_release(self, event=None) -> None:
        if self._hold is not None:
            self.root.after_cancel(self._hold)
            self._hold = None

    # -- helper panel, text size, redraw (G6) -----------------------------------
    def open_helper(self) -> None: helper.open_helper(self)
    def close_helper(self) -> None: helper.close_helper(self)

    def rebuild_ui(self) -> None:
        """Rebuild the window at the current text scale and show the current screen again."""
        self.base = max(12, round(self._base0 * self.text_scale))
        for w in self.root.winfo_children():
            if not isinstance(w, tk.Toplevel):
                w.destroy()
        self._build_chrome()
        if self._redraw is not None and not self.worker.busy:
            fn, args = self._redraw
            fn(self, *args)
        else:
            self.show_language()

    def _nav(self, fn, *args) -> None:
        """Show a screen and remember how, so it can be redrawn (text size change)."""
        self._redraw = (fn, args)
        fn(self, *args)

    # -- screen plumbing (used by app/screens) ---------------------------------
    @property
    def screen_token(self) -> int:
        """Changes every time a new screen is shown; compare to drop stale callbacks."""
        return self._screen

    def new_screen(self, name: str, step: int, title: str = "", body: str = "", say: str = "") -> tk.Frame:
        """Clear the content and bottom bar, set the step, show title/body, speak ``say or body``."""
        self._screen += 1
        self.screen_name = name
        self._last_input = time.monotonic()   # idle time counts from the screen change or the last input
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
                extras: tuple = (), wide: bool = False) -> None:
        """Bottom bar: back (left), extras (middle), primary (right). primary = (text, cmd, kind, icon).

        ``wide`` makes the primary button fill the bar and at least 20 % of the screen height (STOP)."""
        for w in self.bottom.winfo_children():
            w.destroy()
        self.back_cmd = back
        if back is not None:
            self.button(self.bottom, " " + self.t("btn_back"), back, "secondary", ICON["back"]).pack(side="left")
        if primary is not None:
            text, cmd, kind, icon = (tuple(primary) + ("primary", ""))[:4]
            self.primary_cmd = cmd
            if wide:
                b = self.button(self.bottom, " " + text, cmd, kind, icon, scale=2.4, icon_size=int(self.base * 3.2))
                b.configure(pady=max(int(self.base * 0.45), int((self.H * 0.20 - self.base * 3.4) / 2)))
                b.pack(side="right", fill="x", expand=True, padx=(int(self.base * 0.6), 0))
            else:
                self.button(self.bottom, " " + text, cmd, kind, icon, scale=1.45).pack(side="right")
        else:
            self.primary_cmd = None
        for text, cmd, icon in extras:
            self.button(self.bottom, " " + text, cmd, "secondary", icon).pack(side="right", padx=int(self.base * 0.6))

    def live_view(self, parent, width_frac: float, height_frac: float, coach: bool = False,
                  target_cm: Optional[tuple] = None) -> LiveView:
        """Camera view sized to fit; ``coach`` adds the face guide and one plain hint at a time,
        ``target_cm`` = (nearest, farthest) distance the hints steer towards."""
        avail_h = self.H * height_frac
        w = min(self.W * width_frac, avail_h * 16 / 9)
        lv = LiveView(parent, w, w * 9 / 16, self.font(3.2, True, UI_FONT), self.font(1.0, True),
                      font_hint=self.font(1.1, True), font_ring=self.font(1.4, True, UI_FONT))
        lv.coach, lv.target_cm = coach, target_cm
        if coach:
            lv.set_guide("idle")
        self.live = lv
        self._last_seq = -1
        return lv

    def countdown(self, then: Callable[[], None]) -> None:
        """Spoken 3-2-1 over the live view, then ``then()``. Leaving the screen cancels it."""
        if self.live is None or self.countdown_ms <= 0:
            then()
            return
        cd = Countdown(self.live.canvas, font=self.font(4.0, True, UI_FONT), step_ms=self.countdown_ms)
        cd.start(then, lambda n: self.speaker.say(self.t(f"count_{n}")))

    def auto_advance(self, ms: int, fn: Callable[[], None]) -> None:
        """Call ``fn`` after ``ms`` unless the screen changes, showing a shrinking bar so it is no surprise."""
        bar = tk.Canvas(self.content, height=max(6, self.base // 4), bg=BG, highlightthickness=0)
        bar.pack(side="bottom", fill="x", padx=int(self.W * 0.2), pady=int(self.base * 0.4))
        fill = bar.create_rectangle(0, 0, 0, 0, fill=YELLOW, outline="")
        start, token = time.monotonic(), self._screen

        def tick():
            if token != self._screen or not bar.winfo_exists():
                return
            frac = (time.monotonic() - start) * 1000.0 / ms
            if frac >= 1.0:
                fn()
                return
            bar.coords(fill, 0, 0, bar.winfo_width() * (1.0 - frac), bar.winfo_height())
            self.root.after(40, tick)

        tick()

    def run_job(self, name: str, callback: Callable, *args) -> None:
        """Run a worker job; ``callback(ok, value)`` runs on this thread unless the screen changed."""
        self._jobs[name] = (self._screen, callback)
        self.worker.submit(name, *args)

    def later(self, ms: int, fn: Callable) -> None:
        """Run ``fn`` after ``ms`` only if the screen has not changed meanwhile."""
        token = self._screen
        self.root.after(ms, lambda: fn() if token == self._screen else None)

    def toast(self, text: str, kind: str = "error", ms: int = 3000) -> None:
        """Short message that slides in above the action bar for ``ms`` (green ok / red error, with icon).

        A new toast replaces one still on screen, so repeated taps don't stack them."""
        for w in self.content.winfo_children():
            if isinstance(w, Toast):
                w.close()
        Toast(self.content, text, kind, font=self.font(1.1, True), icon_size=int(self.base * 1.6),
              wrap=int(self.W * 0.7), ms=ms)

    def body_flash(self, text: str) -> None:
        """Old name kept for the screens; now shows a Toast."""
        self.toast(text)

    def instruction(self, parent, text: str) -> InstructionBanner:
        """The one instruction of a screen (Instruction size, wraps at 60 % of the width) with a 🔊 repeat button."""
        return InstructionBanner(parent, text, font=self.font(1.2, True), wrap=int(self.W * 0.6),
                                 icon_size=int(self.base * 1.9), on_speak=self.repeat)

    def helper_band(self, parent, text: str = "", title: str = "") -> HelperBand:
        """Blue band for helper-only screens: the band title, then the technical ``text``."""
        return HelperBand(parent, title or self.t("helper_band"), text, font=self.font(0.8, True),
                          icon_size=int(self.base * 1.3), font_detail=self.font(0.6), wrap=int(self.W * 0.85))

    def _poll(self) -> None:
        try:
            if (self.screen_name == "card" and self.helper_panel is None
                    and time.monotonic() - self._last_input > self.idle_reset_s):
                self.next_person()
            if self.screen_name != "language" and not self.speaker.pending:
                status = "" if self.speaker.speaks else self.t("voice_missing", language=self.lang.name)
                if status != self.voice_status:
                    self.voice_status = status
                    self.status_lbl.configure(text=status, font=self.font(0.6))
            lf = self.worker.latest()
            if lf is not None and self.live is not None and lf.seq != self._last_seq:
                self._last_seq = lf.seq
                self.live.show(lf)
                if self.live.coach:
                    key = coaching_hint(lf, self.live.target_cm)
                    self.live.set_hint(self.t(key) if key else "")
                    self.live.set_guide("good" if key is None else "bad")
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
            self._timers["poll"] = self.root.after(15, self._poll)

    # -- navigation: forwarded to app/screens (keep these names: tests and tools use them)
    def show_language(self) -> None: self._nav(language.show_language)
    def choose_language(self, lang: Language) -> None: language.choose_language(self, lang)

    def show_camera(self) -> None: camera.show_camera(self)
    def restart_camera(self) -> None: camera.restart_camera(self)
    def start_demo(self) -> None: camera.start_demo(self)
    def show_a4_distance(self) -> None: self._nav(camera.show_a4_distance)
    def show_a4(self, cm: int) -> None: camera.show_a4(self, cm)
    def manual_a4(self, cm: int) -> None: camera.manual_a4(self, cm)
    def accept_a4(self, px: float, cm: int, method: str) -> None: camera.accept_a4(self, px, cm, method)

    def show_zero(self) -> None: self._nav(reference.show_zero)
    def start_zero(self) -> None: reference.start_zero(self)
    def done_zero(self, ok: bool, value) -> None: reference.done_zero(self, ok, value)

    def task_ids(self) -> List[str]: return tasks.task_ids(self)
    def task_label(self, task_id: str) -> str: return tasks.task_label(self, task_id)
    def show_tasks(self) -> None: self._nav(tasks.show_tasks)
    def finish_tasks(self) -> None: tasks.finish_tasks(self)
    def show_task_intro(self, task_id: str) -> None: self._nav(tasks.show_task_intro, task_id)
    def start_capture(self, task_id: str) -> None: tasks.start_capture(self, task_id)
    def done_capture(self, task_id: str, ok: bool, value) -> None: tasks.done_capture(self, task_id, ok, value)
    def failure_reason(self, value) -> str: return tasks.failure_reason(self, value)

    def ensure_voice_stop(self) -> None: focus.ensure_voice_stop(self)
    def stop_signal(self) -> CombinedStopSignal: return focus.stop_signal(self)
    def show_focus(self, kind: str) -> None: self._nav(focus.show_focus, kind)
    def start_trial(self, kind: str) -> None: focus.start_trial(self, kind)
    def done_trial(self, kind: str, ok: bool, value) -> None: focus.done_trial(self, kind, ok, value)

    def show_card(self) -> None: result.show_card(self)
    def build_outputs(self) -> Dict[str, str]: return result.build_outputs(self)
    def display_card(self, box: dict) -> None: self._nav(result.display_card, box)
    def show_result_tab(self, name: str) -> None: result.show_result_tab(self, name)
    def full_card(self, path: str) -> None: result.full_card(self, path)
    def next_person(self) -> None: result.next_person(self)

    # -- quit -------------------------------------------------------------------
    def quit(self, confirm: bool = True) -> None:
        if confirm and not messagebox.askyesno("Nayan Mitra", self.t("quit_confirm"), parent=self.root):
            return
        if isinstance(self.voice_stop, VoskStopSignal):
            self.voice_stop.close()
        self.worker.stop()
        self.speaker.close()
        for seq in ("<Any-KeyPress>", "<Any-ButtonPress>"):   # app-wide input watchers (idle reset)
            try:
                self.root.unbind_all(seq)
            except tk.TclError:
                pass
        for timer in self._timers.values():   # no "invalid command name" errors after destroy
            try:
                self.root.after_cancel(timer)
            except tk.TclError:
                pass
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
