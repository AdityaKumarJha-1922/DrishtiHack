"""Step 5: near and far focus tests (three trials each)."""
from __future__ import annotations

import math
import threading
import tkinter as tk

from app.config import FAR_START_MAX_CM
from app.icons import ICON, emoji_image
from app.ui.theme import BG, FG, MUTED, PANEL, YELLOW
from app.worker import DemoWorker
from core.focus_tests import N_TRIALS, CombinedStopSignal, PointTrial, VoskStopSignal


def ensure_voice_stop(app) -> None:
    """Load the offline keyword spotter in the background (live mode only)."""
    if not app.use_voice_stop or app.voice_stop is not None:
        return
    app.voice_stop = "loading"

    def load():
        sig, _ = VoskStopSignal.create()
        app.voice_stop = sig

    threading.Thread(target=load, daemon=True).start()


def stop_signal(app) -> CombinedStopSignal:
    voice = app.voice_stop if isinstance(app.voice_stop, VoskStopSignal) else None
    return CombinedStopSignal(voice, app.stop_key)


def _dots(app, kind: str) -> str:
    """Trial dots: one ● per finished trial, ○ for the rest."""
    done = len(app.trials[kind])
    return " ".join("●" if i < done else "○" for i in range(N_TRIALS))


def _move_key(kind: str) -> str:
    return "move_closer" if kind == "near" else "move_away"


def _arrow(kind: str) -> str:
    return ICON["closer"] if kind == "near" else ICON["away"]


def _title(app, kind: str) -> str:
    n = len(app.trials[kind]) + 1
    return app.t(f"{kind}_title") + "   ·   " + app.t("trial_counter", n=n, total=N_TRIALS)


def show_focus(app, kind: str) -> None:
    if isinstance(app.worker, DemoWorker) and not app.worker.has_focus_data:
        app.show_card()
        return
    app.ensure_voice_stop()
    n = len(app.trials[kind]) + 1
    body = app.t(f"{kind}_body")
    f = app.new_screen(f"{kind}_intro", 5, _title(app, kind), say=app.t(f"{kind}_say") if n == 1 else body)
    app.label(f, _dots(app, kind), 1.8, True, fg=YELLOW).pack()

    # How to do it, as three pictures: card next to the camera -> move -> blurred? stop.
    strip = tk.Frame(f, bg=BG)
    strip.pack(expand=True)
    icon = int(app.base * 4.2)
    panels = (((ICON["sheet"], ICON["camera"]), app.t("strip_card")),
              ((_arrow(kind),), app.t(_move_key(kind))),
              ((ICON["stop"],), app.t("strip_stop")))
    for i, (icons, caption) in enumerate(panels):
        if i:
            tk.Label(strip, image=app.photo(ICON["next"], app.base * 1.6), bg=BG).pack(side="left", padx=app.base)
        cell = tk.Frame(strip, bg=PANEL, padx=app.base, pady=int(app.base * 0.6))
        cell.pack(side="left")
        pics = tk.Frame(cell, bg=PANEL)
        pics.pack()
        for emoji in icons:
            tk.Label(pics, image=app.photo(emoji, icon // (len(icons) ** 0.5)), bg=PANEL).pack(side="left")
        tk.Label(cell, text=caption, font=app.font(1.0, True), fg=FG, bg=PANEL,
                 wraplength=int(app.W * 0.2), justify="center").pack(pady=(int(app.base * 0.3), 0))
    app.instruction(f, body).pack(pady=int(app.base * 0.5))
    nxt = (lambda: app.show_focus("far")) if kind == "near" else app.show_card
    back = app.show_tasks if kind == "near" else (lambda: app.show_focus("near"))
    app.actions((app.t("btn_start"), lambda: app.start_trial(kind), "primary", ICON["eye"]), back=back,
                extras=((app.t("btn_skip"), nxt, ICON["next"]),))


def start_trial(app, kind: str) -> None:
    if app.worker.busy:
        return
    lf = app.worker.latest()
    if kind == "far" and not app.worker.demo and lf is not None and lf.distance_cm > FAR_START_MAX_CM:
        app.prompt(app.t("far_closer"))
        app.toast(app.t("far_closer"))
        return
    move = app.t(_move_key(kind))
    f = app.new_screen(f"{kind}_trial", 5, _title(app, kind), say=move)
    row = tk.Frame(f, bg=BG)
    row.pack(expand=True)
    lv = app.live_view(row, 0.55, 0.5)
    lv.canvas.pack(side="left")

    side = tk.Frame(row, bg=BG)
    side.pack(side="left", padx=int(app.base * 1.5))
    distance = tk.Label(side, text="--", font=app.font(3.4, True), fg=FG, bg=BG)
    distance.pack()
    tk.Label(side, image=app.photo(_arrow(kind), app.base * 3), bg=BG).pack(pady=int(app.base * 0.3))
    app.label(side, move, 1.2, True, fg=YELLOW, wrap=int(app.W * 0.3)).pack()
    app.label(side, _dots(app, kind), 1.4, True, fg=MUTED).pack(pady=int(app.base * 0.3))
    if isinstance(app.voice_stop, VoskStopSignal):
        _pulsing_mic(app, side)
    no_end = "btn_never_clear" if kind == "near" else "btn_still_clear"
    app.button(side, " " + app.t(no_end), app.worker.limit_flag.set, "secondary",
               ICON["fail"] if kind == "near" else ICON["ok"], scale=0.9).pack(pady=(int(app.base * 0.6), 0))

    def on_live(lf):
        distance.configure(text=app.t("distance_cm", cm=f"{lf.distance_cm:.0f}") if math.isfinite(lf.distance_cm)
                           else "--")

    app.on_live = on_live

    def cancel():
        app.worker.cancel()
        app.show_focus(kind)

    app.actions((app.t("btn_stop"), lambda: app.stop_key.trigger("key"), "stop", ICON["stop"]), back=cancel,
                wide=True)
    app.run_job("trial", lambda ok, v: app.done_trial(kind, ok, v), kind, app.stop_signal())


def _pulsing_mic(app, parent) -> None:
    """🎤 that pulses while voice stop listens, with the "you can say stop" line."""
    from PIL import ImageTk

    size = int(app.base * 2.2)
    bright = app.keep_image(ImageTk.PhotoImage(emoji_image(ICON["mic"], size)))
    dim = app.keep_image(ImageTk.PhotoImage(emoji_image(ICON["mic"], int(size * 0.75))))
    mic = tk.Label(parent, image=bright, bg=BG, width=size, height=size)
    mic.pack(pady=(int(app.base * 0.4), 0))
    app.label(parent, app.t("voice_on"), 0.9, fg=MUTED, wrap=int(app.W * 0.3)).pack()
    state = {"on": True}

    def pulse():
        if not mic.winfo_exists():
            return
        state["on"] = not state["on"]
        mic.configure(image=bright if state["on"] else dim)
        app.later(600, pulse)

    app.later(600, pulse)


def done_trial(app, kind: str, ok: bool, value) -> None:
    if ok and isinstance(value, PointTrial) and value.usable:
        app.trials[kind].append(value)
        app.prompt(app.t("trial_good"))
        app.toast(app.t("trial_good"), "ok", ms=1500)
        if len(app.trials[kind]) >= N_TRIALS:
            app.later(900, (lambda: app.show_focus("far")) if kind == "near" else app.show_card)
        else:
            app.later(900, lambda: app.show_focus(kind))
        app.actions()
        return
    app.show_focus(kind)
    app.prompt(app.t("trial_retry"))
    app.toast(app.t("trial_retry"))
