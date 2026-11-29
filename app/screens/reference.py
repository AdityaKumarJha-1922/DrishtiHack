"""Step 3: zero reference (look straight at the camera for one second)."""
from __future__ import annotations

import tkinter as tk

from app.icons import ICON
from app.ui.theme import BG, RED, YELLOW
from core.capture import Session


def show_zero(app) -> None:
    f = app.new_screen("zero", 3, app.t("zero_title"), app.t("zero_body"), app.t("zero_say"))
    row = tk.Frame(f, bg=BG)
    row.pack()
    tk.Label(row, image=app.photo(ICON["glasses"], app.base * 4, "❌"), bg=BG).pack(side="left", padx=app.base)
    lv = app.live_view(row, 0.62, 0.52)
    lv.canvas.pack(side="left")
    app.actions((app.t("btn_start"), app.start_zero, "primary", ICON["eye"]), back=app.show_camera)


def start_zero(app) -> None:
    if app.worker.busy:
        return
    app.live.set_text(app.t("zero_hold"), YELLOW)
    app.actions()
    app.run_job("zero", app.done_zero)


def done_zero(app, ok: bool, value) -> None:
    if not ok:
        app.live.set_text(app.t("zero_fail"), RED)
        app.prompt(app.t("zero_fail"))
        app.actions((app.t("btn_retry"), app.start_zero, "primary", ICON["eye"]), back=app.show_camera)
        return
    app.worker.person = value
    app.session = Session(camera=app.worker.cam, person=value)
    app.tasks.clear()
    app.trials = {"near": [], "far": []}
    f = app.new_screen("zero_ok", 3, app.t("zero_ok"))
    tk.Label(f, image=app.photo(ICON["ok"], app.base * 6), bg=BG).pack(pady=app.base)
    app.actions((app.t("btn_next"), app.show_tasks, "primary", ICON["next"]))
    app.later(1500, app.show_tasks)
