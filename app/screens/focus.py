"""Step 5: near and far focus tests (three trials each)."""
from __future__ import annotations

import math
import threading
import tkinter as tk

from app.config import FAR_START_MAX_CM
from app.icons import ICON
from app.ui.theme import BG, GREEN, MUTED, RED, YELLOW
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


def show_focus(app, kind: str) -> None:
    if isinstance(app.worker, DemoWorker) and not app.worker.has_focus_data:
        app.show_card()
        return
    app.ensure_voice_stop()
    n = len(app.trials[kind]) + 1
    title = app.t(f"{kind}_title") + "   ·   " + app.t("trial_counter", n=n, total=N_TRIALS)
    body = app.t(f"{kind}_body")
    f = app.new_screen(f"{kind}_intro", 5, title, body, app.t(f"{kind}_say") if n == 1 else body)
    row = tk.Frame(f, bg=BG)
    row.pack()
    tk.Label(row, image=app.photo(ICON["sheet"], app.base * 4, ICON["near"] if kind == "near" else ICON["far"]),
             bg=BG).pack(side="left", padx=app.base)
    lv = app.live_view(row, 0.55, 0.42)
    lv.canvas.pack(side="left")
    app.on_live = lambda lf: lv.set_big(app.t("distance_cm", cm=f"{lf.distance_cm:.0f}")
                                        if math.isfinite(lf.distance_cm) else "")
    nxt = (lambda: app.show_focus("far")) if kind == "near" else app.show_card
    back = app.show_tasks if kind == "near" else (lambda: app.show_focus("near"))
    app.actions((app.t("btn_start"), lambda: app.start_trial(kind), "primary", ICON["eye"]), back=back,
                extras=((app.t("btn_skip"), nxt, ICON["next"]),))


def start_trial(app, kind: str) -> None:
    if app.worker.busy:
        return
    lf = app.worker.latest()
    if kind == "far" and not app.worker.demo and lf is not None and lf.distance_cm > FAR_START_MAX_CM:
        app.live.set_text(app.t("far_closer"), RED)
        app.prompt(app.t("far_closer"))
        return
    n = len(app.trials[kind]) + 1
    title = app.t(f"{kind}_title") + "   ·   " + app.t("trial_counter", n=n, total=N_TRIALS)
    move = app.t("move_closer" if kind == "near" else "move_away")
    f = app.new_screen(f"{kind}_trial", 5, title, say=move)
    lv = app.live_view(f, 0.7, 0.55)
    lv.canvas.pack()
    lv.set_text(move, YELLOW)
    if isinstance(app.voice_stop, VoskStopSignal):
        app.label(f, app.t("voice_on"), 0.9, fg=MUTED).pack()
    app.on_live = lambda lf: lv.set_big(app.t("distance_cm", cm=f"{lf.distance_cm:.0f}")
                                        if math.isfinite(lf.distance_cm) else "--")

    def cancel():
        app.worker.cancel()
        app.show_focus(kind)

    no_end = "btn_never_clear" if kind == "near" else "btn_still_clear"
    app.actions((app.t("btn_stop"), lambda: app.stop_key.trigger("key"), "stop", ICON["stop"]), back=cancel,
                extras=((app.t(no_end), app.worker.limit_flag.set, ICON["fail"] if kind == "near" else ICON["ok"]),))
    app.run_job("trial", lambda ok, v: app.done_trial(kind, ok, v), kind, app.stop_signal())


def done_trial(app, kind: str, ok: bool, value) -> None:
    if ok and isinstance(value, PointTrial) and value.usable:
        app.trials[kind].append(value)
        app.prompt(app.t("trial_good"))
        if len(app.trials[kind]) >= N_TRIALS:
            app.later(600, (lambda: app.show_focus("far")) if kind == "near" else app.show_card)
        else:
            app.later(600, lambda: app.show_focus(kind))
        if app.live is not None:
            app.live.set_text(app.t("trial_good"), GREEN)
        app.actions()
        return
    app.show_focus(kind)
    app.prompt(app.t("trial_retry"))
    app.body_flash(app.t("trial_retry"))
