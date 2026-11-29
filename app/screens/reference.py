"""Step 3: zero reference (look straight at the camera for one second).

Left: a picture checklist (glasses off, camera at eye level, look at the camera);
the last two are ticked live from the camera. Right: the coached live view.
"""
from __future__ import annotations

import tkinter as tk

from core import constants as C
from core.capture import Session

from app.icons import ICON
from app.ui.coaching import REFERENCE_RANGE_CM
from app.ui.theme import BG, FG, GREEN, PANEL, RED, YELLOW

#: The face centre counts as "camera at eye level" in this band of the frame height.
EYE_LEVEL_Y = (0.25, 0.60)

#: (check id, icon, badge, translation key)
CHECKS = (("glasses", ICON["glasses"], ICON["fail"], "ref_glasses"),
          ("level", ICON["camera"], "", "ref_level"),
          ("look", ICON["eye"], "", "ref_look"))


def show_zero(app) -> None:
    f = app.new_screen("zero", 3, app.t("zero_title"), say=app.t("zero_say"))
    row = tk.Frame(f, bg=BG)
    row.pack(expand=True)
    checks = tk.Frame(row, bg=BG)
    checks.pack(side="left", padx=(0, app.base))
    marks = {}
    for key, icon, badge, text_key in CHECKS:
        cell = tk.Frame(checks, bg=PANEL, padx=int(app.base * 0.5), pady=int(app.base * 0.3))
        cell.pack(fill="x", pady=int(app.base * 0.25))
        tk.Label(cell, image=app.photo(icon, app.base * 2.4, badge), bg=PANEL).pack(side="left")
        tk.Label(cell, text=app.t(text_key), font=app.font(1.0, True), fg=FG, bg=PANEL,
                 wraplength=int(app.W * 0.16), justify="left").pack(side="left", padx=int(app.base * 0.4))
        mark = tk.Label(cell, text="", font=app.font(1.3, True), fg=GREEN, bg=PANEL, width=2)
        mark.pack(side="right")
        marks[key] = mark
    lv = app.live_view(row, 0.55, 0.5, coach=True, target_cm=REFERENCE_RANGE_CM)
    lv.canvas.pack(side="left")
    lv.set_progress(None, seconds=C.CALIBRATION_SECONDS)

    def on_live(lf):
        level = lf.found and (lf.face_box is None or
                              EYE_LEVEL_Y[0] <= (lf.face_box[1] + lf.face_box[3]) / 2 / lf.size[1] <= EYE_LEVEL_Y[1])
        marks["level"].configure(text="✓" if level else "")
        marks["look"].configure(text="✓" if lf.ok else "")

    app.on_live = on_live
    app.actions((app.t("btn_start"), app.start_zero, "primary", ICON["eye"]), back=app.show_language)


def start_zero(app) -> None:
    if app.worker.busy or app.live is None:
        return
    app.live.set_text(app.t("zero_hold"), YELLOW)
    app.actions(back=app.show_zero)
    app.countdown(lambda: app.run_job("zero", app.done_zero))


def done_zero(app, ok: bool, value) -> None:
    if not ok:
        if app.live is not None:
            app.live.set_text(app.t("zero_fail"), RED)
        app.prompt(app.t("zero_fail"))
        app.toast(app.t("zero_fail"))
        app.actions((app.t("btn_retry"), app.start_zero, "primary", ICON["eye"]), back=app.show_language)
        return
    app.worker.person = value
    app.session = Session(camera=app.worker.cam, person=value)
    app.tasks.clear()
    app.trials = {"near": [], "far": []}
    f = app.new_screen("zero_ok", 3, app.t("zero_ok"))
    tk.Label(f, image=app.photo(ICON["ok"], app.base * 6), bg=BG).pack(expand=True)
    app.actions((app.t("btn_next"), app.show_tasks, "primary", ICON["next"]))
    app.auto_advance(1500, app.show_tasks)

