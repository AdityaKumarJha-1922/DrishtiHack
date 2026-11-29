"""Helper panel (G6): settings and status for the person running the session.

Opened by holding the app title for 2 seconds or pressing F2; never shown to
patients by default. It is an overlay on top of the current screen; closing it
returns to that screen. While it is open, SPACE/ENTER do not reach the screen.
"""
from __future__ import annotations

import tkinter as tk

from app.ui.theme import BG, FG, HELPER, MUTED, PANEL

#: Allowed text-size steps (multiples of the screen's base size).
TEXT_SCALES = (0.85, 1.0, 1.15, 1.3)


def open_helper(app) -> None:
    if app.helper_panel is not None:
        return
    panel = tk.Frame(app.root, bg=BG, highlightthickness=6, highlightbackground=HELPER)
    panel.place(x=0, y=0, relwidth=1, relheight=1)
    panel.lift()
    app.helper_panel = panel
    _fill(app, panel)


def close_helper(app) -> None:
    if app.helper_panel is not None:
        app.helper_panel.destroy()
        app.helper_panel = None


def _row(app, parent, title: str) -> tk.Frame:
    row = tk.Frame(parent, bg=PANEL, padx=app.base, pady=int(app.base * 0.4))
    row.pack(fill="x", padx=app.base * 2, pady=int(app.base * 0.25))
    tk.Label(row, text=title, font=app.font(1.0, True), fg=FG, bg=PANEL, width=14, anchor="w").pack(side="left")
    return row


def _fill(app, panel) -> None:
    for w in panel.winfo_children():
        w.destroy()
    app.helper_band(panel, app.t("helper_hint"), title=app.t("helper_title")).pack(fill="x")
    body = tk.Frame(panel, bg=BG)
    body.pack(fill="both", expand=True, pady=app.base)
    w = app.worker

    row = _row(app, body, app.t("helper_text_size"))
    for label, step in (("A−", -1), ("A+", +1)):
        app.button(row, label, lambda s=step: set_text_scale(app, s), "helper", scale=1.1).pack(
            side="left", padx=int(app.base * 0.3))
    tk.Label(row, text=f"{round(app.text_scale * 100)} %", font=app.font(1.0), fg=MUTED, bg=PANEL).pack(
        side="left", padx=app.base)

    row = _row(app, body, app.t("helper_camera"))
    if w.demo:
        status = app.t("demo_badge")
    elif w.error:
        status = w.error
    elif not w.ready:
        status = app.t("starting_camera")
    else:
        cal = f"f = {w.cam.f_px:.0f} px" if w.cam is not None else app.t("helper_not_calibrated")
        status = f"#{app.camera_index}  {w.size[0]}×{w.size[1]}  {cal}"
    tk.Label(row, text=status, font=app.font(0.8), fg=MUTED, bg=PANEL, wraplength=int(app.W * 0.35),
             justify="left").pack(side="left", padx=(0, app.base))
    for index in (0, 1, 2):
        app.button(row, str(index), lambda i=index: switch_camera(app, i), "helper", scale=1.0).pack(
            side="left", padx=int(app.base * 0.2))
    app.button(row, app.t("helper_recalibrate"), lambda: recalibrate(app), "helper", scale=0.9).pack(
        side="left", padx=int(app.base * 0.6))

    row = _row(app, body, app.t("helper_voice"))
    voice = app.speaker.voice_name if app.speaker.speaks else app.t("voice_missing", language=app.lang.name)
    tk.Label(row, text=voice, font=app.font(0.8), fg=MUTED, bg=PANEL, wraplength=int(app.W * 0.4),
             justify="left").pack(side="left", padx=(0, app.base))
    app.button(row, app.t("helper_voice_test"), lambda: app.speaker.say(app.t("lang_say")), "helper",
               scale=0.9).pack(side="left")

    row = _row(app, body, app.t("btn_demo"))
    app.button(row, app.t("btn_demo"), lambda: run_demo(app), "helper", scale=0.9).pack(side="left")

    row = _row(app, body, app.t("helper_output"))
    tk.Label(row, text=str(app.out_dir), font=app.font(0.8), fg=MUTED, bg=PANEL).pack(side="left")

    bar = tk.Frame(panel, bg=BG)
    bar.pack(side="bottom", fill="x", padx=app.base, pady=app.base)
    app.button(bar, " " + app.t("helper_close"), lambda: close_helper(app), "primary", scale=1.3).pack(side="right")


def set_text_scale(app, step: int) -> None:
    """Make all text bigger/smaller; the screen is rebuilt at the new size."""
    i = min(range(len(TEXT_SCALES)), key=lambda k: abs(TEXT_SCALES[k] - app.text_scale))
    i = max(0, min(len(TEXT_SCALES) - 1, i + step))
    app.text_scale = TEXT_SCALES[i]
    close_helper(app)
    app.rebuild_ui()
    open_helper(app)


def switch_camera(app, index: int) -> None:
    if app.worker.demo:
        return
    app.camera_index = index
    close_helper(app)
    app.restart_camera()


def recalibrate(app) -> None:
    if app.worker.demo or not app.worker.ready:
        return
    close_helper(app)
    app.show_a4_distance()


def run_demo(app) -> None:
    close_helper(app)
    app.start_demo()
