"""Step 2: camera setup (helper): start-up, errors, A4 calibration."""
from __future__ import annotations

import tkinter as tk
from typing import List

import numpy as np

from app.config import A4_STABLE_FRAMES, A4_STABLE_SPREAD, DEMO_SESSION
from app.icons import ICON
from app.ui.theme import BG, GREEN, RED, YELLOW
from app.worker import DemoWorker, LiveFrame, LiveWorker
from core.camera import focal_from_a4, make_calibration, save_calibration
from core.capture import Session


def show_camera(app) -> None:
    """Patient view of the camera step: a short wait, then straight on to the reference step.

    The helper-only screens (A4 calibration) appear only when no calibration exists, or
    from the helper panel. Technical details go into the blue helper band.
    """
    w = app.worker
    if w.error:
        f = app.new_screen("camera_error", 2, app.t("camera_not_ready"), say=app.t("camera_error"))
        app.helper_band(f, w.error).pack(fill="x", padx=app.base, pady=(0, app.base))
        tk.Label(f, image=app.photo(ICON["camera"], app.base * 5, ICON["fail"]), bg=BG).pack(pady=app.base)
        app.instruction(f, app.t("camera_error")).pack()
        extras = ((app.t("btn_demo"), app.start_demo, ICON["demo"]),) if DEMO_SESSION.is_file() else ()
        app.actions((app.t("btn_retry"), app.restart_camera, "primary", ICON["camera"]),
                    back=app.show_language, extras=extras)
        return
    if not w.ready:
        if app.screen_name != "camera_wait":
            f = app.new_screen("camera_wait", 2, app.t("starting_camera"))
            tk.Label(f, image=app.photo(ICON["camera"], app.base * 5), bg=BG).pack(expand=True)
            app.actions(back=app.show_language)
        app.later(250, app.show_camera)
        return
    if w.demo or w.cam is not None:
        app.show_zero()
    else:
        app.show_a4_distance()


def _helper_screen(app, name: str, body: str, say: str = ""):
    """A helper-only screen: blue band on top, then the title and the instruction."""
    f = app.new_screen(name, 2, app.t("calib_title"), say=say or body)
    app.helper_band(f).pack(fill="x", padx=app.base, pady=(0, int(app.base * 0.4)))
    app.instruction(f, body).pack(pady=(0, int(app.base * 0.4)))
    return f


def restart_camera(app) -> None:
    app.worker.stop()
    app.worker = LiveWorker(app.camera_index).start()
    app.show_camera()


def start_demo(app) -> None:
    app.worker.stop()
    app.worker = DemoWorker(Session.load(str(DEMO_SESSION))).start()
    app.demo_source = str(DEMO_SESSION)
    app.use_voice_stop = False
    app.show_camera()


def show_a4_distance(app) -> None:
    f = _helper_screen(app, "a4_distance", app.t("calib_distance_q"))
    tk.Label(f, image=app.photo(ICON["sheet"], app.base * 4), bg=BG).pack(pady=app.base)
    row = tk.Frame(f, bg=BG)
    row.pack(pady=app.base)
    for cm in (30, 40, 50):
        app.button(row, app.t("distance_cm", cm=cm), lambda c=cm: app.show_a4(c), "primary",
                   scale=2.0).pack(side="left", padx=app.base)
    app.actions(back=app.show_camera)


def show_a4(app, cm: int) -> None:
    app.worker.mode = "a4"
    f = _helper_screen(app, "a4", app.t("calib_body", cm=cm), app.t("calib_say", cm=cm))
    lv = app.live_view(f, 0.8, 0.5)
    lv.canvas.pack()
    hist: List[float] = []

    def on_live(lf: LiveFrame) -> None:
        lv.set_border(GREEN if lf.a4 is not None else RED)  # follows the sheet, not the face
        if lf.a4 is None:
            hist.clear()
            lv.show_quad(None, lf.size)
            lv.set_text(app.t("calib_notfound"), RED)
            return
        px, quad = lf.a4
        lv.show_quad(quad, lf.size)
        lv.set_text(app.t("calib_found"), GREEN)
        hist.append(px)
        recent = hist[-A4_STABLE_FRAMES:]
        if len(recent) == A4_STABLE_FRAMES:
            med = float(np.median(recent))
            if (max(recent) - min(recent)) / med < A4_STABLE_SPREAD:
                app.accept_a4(med, cm, "a4_auto")

    app.on_live = on_live

    def back():
        app.worker.mode = "preview"
        app.show_a4_distance()

    app.actions(back=back, extras=((app.t("calib_manual"), lambda: app.manual_a4(cm), ICON["sheet"]),))


def manual_a4(app, cm: int) -> None:
    """Freeze the frame; the helper taps both ends of the 297 mm edge."""
    lv = app.live
    if lv is None or lv.last is None or lv.last.image is None:
        return
    frozen = lv.last
    app.on_live = None
    app.live = None  # stop updating the canvas; keep it on screen
    lv.show(frozen)
    lv.show_quad(None, frozen.size)
    lv.set_text(app.t("calib_manual_body"), YELLOW)
    app.toast(app.t("calib_manual_body"), "ok", ms=4000)
    app.prompt(app.t("calib_manual_body"))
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
                app.actions((app.t("btn_ok"), lambda: app.accept_a4(px, cm, "a4_manual"), "primary", ICON["ok"]),
                            back=lambda: app.show_a4(cm))

    lv.canvas.bind("<Button-1>", click)
    app.actions(back=lambda: app.show_a4(cm))


def accept_a4(app, px: float, cm: int, method: str) -> None:
    w, h = app.worker.size
    cam = make_calibration(app.camera_index, w, h, focal_from_a4(px, cm * 10.0), method=method,
                           a4_px=px, a4_distance_mm=cm * 10.0)
    save_calibration(cam)
    app.worker.cam = cam
    app.worker.mode = "preview"
    f = app.new_screen("a4_ok", 2, app.t("calib_ok"))
    app.helper_band(f, f"f = {cam.f_px:.0f} px  ({px:.0f} px @ {cm} cm)").pack(fill="x", padx=app.base)
    tk.Label(f, image=app.photo(ICON["ok"], app.base * 5), bg=BG).pack(expand=True)
    app.actions((app.t("btn_next"), app.show_zero, "primary", ICON["next"]), back=app.show_a4_distance)
    app.auto_advance(1800, app.show_zero)
