"""Step 6: save the session, render the report, show the result in two tabs.

"For you" (the patient, default): one plain sentence per task.
"For the eye doctor": lens map, SMS, QR code of the SMS, copy and full card.
The disclaimer is visible on both tabs.
"""
from __future__ import annotations

import math
import os
import threading
import tkinter as tk
from pathlib import Path
from typing import Dict, List, Tuple

from PIL import Image, ImageTk

from app.icons import ICON, task_emoji
from app.ui.theme import BG, DARK, FG, GREEN, MONO_FONT, MUTED, PANEL, SECONDARY, YELLOW
from app.worker import DemoWorker
from core.capture import Session
from core.focus_tests import VoskStopSignal, build_focus_profile, write_to_session
from core.report import build_report_data, write_report

#: Patient sentence per task status (keys result_<status>) and the icon shown with it.
STATUS_ICON = {"clear": ICON["ok"], "near_gap": ICON["glasses"], "far_gap": ICON["glasses"], "unknown": "❔"}


def task_statuses(data) -> List[Tuple[str, str]]:
    """(task id, status) per task from the report data, using only the existing gap fields:

    near_gap  the task is closer than the measured near point (its demand is above the clear range)
    far_gap   the task is farther than the measured far point (below the clear range)
    clear     inside the clear range
    unknown   focus tests missing or inconsistent, so there is no clear range
    """
    near, far = data.near_D, data.far_D
    known = math.isfinite(near) and math.isfinite(far) and near > far
    out = []
    for r in data.rows:
        if not known or not math.isfinite(r.demand_D):
            status = "unknown"
        elif r.gap_span is not None:
            status = "near_gap" if r.demand_D > near else "far_gap"
        else:
            status = "clear"
        out.append((r.name, status))
    return out


def show_card(app) -> None:
    if isinstance(app.voice_stop, VoskStopSignal):
        app.voice_stop.close()
    app.voice_stop = None
    f = app.new_screen("card_wait", 6, app.t("card_preparing"))
    tk.Label(f, image=app.photo(ICON["card"], app.base * 5), bg=BG).pack(pady=app.base)
    app.actions()
    token = app.screen_token
    box: dict = {}

    def work():
        try:
            box["paths"] = app.build_outputs()
        except Exception as exc:  # pragma: no cover - shown on screen
            box["error"] = repr(exc)

    th = threading.Thread(target=work, daemon=True)
    th.start()

    def wait():
        if th.is_alive():
            app.root.after(100, wait)
        elif token == app.screen_token:
            app.display_card(box)

    wait()


def build_outputs(app) -> Dict:
    """Save the session (with focus results) and render the report. Runs off the UI thread."""
    session = app.session or Session(camera=app.worker.cam, person=app.worker.person)
    session.tasks = list(app.tasks.values())
    if app.trials["near"] or app.trials["far"]:
        write_to_session(session, build_focus_profile(app.trials["near"], app.trials["far"], session.tasks))
    session.notes["app"] = {"language": app.lang.code, "demo_replay_of": app.demo_source}
    path = session.save(app.out_dir)
    stem = Path(path).stem
    paths = write_report(session, os.path.join(app.out_dir, "reports"), stem)
    paths["session"] = path
    with open(paths["sms"], encoding="utf-8") as fh:
        paths["sms_text"] = fh.read().strip()
    paths["statuses"] = task_statuses(build_report_data(session))
    app.result = paths
    return paths


def display_card(app, box: dict) -> None:
    if "error" in box:
        f = app.new_screen("card_error", 6, app.t("reason_other"))
        app.helper_band(f, box["error"]).pack(fill="x", padx=app.base)
        app.actions((app.t("btn_retry"), app.show_card, "primary", ICON["card"]), back=app.show_tasks)
        return
    f = app.new_screen("card", 6, app.t("card_title"), say=app.t("card_say"))
    tabs = tk.Frame(f, bg=BG)
    tabs.pack(pady=(0, int(app.base * 0.4)))
    app.result_tabs = {}
    for name, key in (("you", "tab_you"), ("doctor", "tab_doctor")):
        b = tk.Button(tabs, text=app.t(key), command=lambda n=name: app.show_result_tab(n),
                      font=app.font(1.2, True), relief="flat", bd=0, takefocus=0, cursor="hand2",
                      padx=int(app.base * 1.2), pady=int(app.base * 0.35))
        b.pack(side="left", padx=int(app.base * 0.3))
        app.result_tabs[name] = b
    app.label(f, app.t("disclaimer"), 0.95, True, fg=YELLOW).pack(side="bottom", pady=(0, int(app.base * 0.3)))
    app.result_body = tk.Frame(f, bg=BG)
    app.result_body.pack(fill="both", expand=True, padx=app.base)
    app.actions((app.t("btn_new"), app.next_person, "primary", ICON["new"]))
    app.show_result_tab("you")


def show_result_tab(app, name: str) -> None:
    """Switch between the patient tab ("you") and the eye-doctor tab ("doctor")."""
    app.result_tab = name
    for tab, button in app.result_tabs.items():
        active = tab == name
        button.configure(bg=YELLOW if active else SECONDARY, fg=DARK if active else FG,
                         activebackground=YELLOW if active else FG)
    for w in app.result_body.winfo_children():
        w.destroy()
    (_patient_tab if name == "you" else _doctor_tab)(app, app.result_body)


def _patient_tab(app, parent) -> None:
    rows = tk.Frame(parent, bg=BG)
    rows.pack(expand=True)
    icon = int(app.base * 2.6)
    for task_id, status in app.result.get("statuses", []):
        row = tk.Frame(rows, bg=PANEL, padx=app.base, pady=int(app.base * 0.3))
        row.pack(fill="x", pady=int(app.base * 0.2))
        tk.Label(row, image=app.photo(task_emoji(task_id), icon), bg=PANEL).pack(side="left")
        tk.Label(row, image=app.photo(STATUS_ICON[status], int(icon * 0.95)), bg=PANEL).pack(
            side="left", padx=(int(app.base * 0.3), int(app.base * 0.6)))
        tk.Label(row, text=app.t(f"result_{status}", task=app.task_label(task_id)), font=app.font(1.15, True),
                 fg=FG, bg=PANEL, wraplength=int(app.W * 0.6), justify="left", anchor="w").pack(
            side="left", fill="x", expand=True)


def _doctor_tab(app, parent) -> None:
    paths = app.result
    left = tk.Frame(parent, bg=BG)
    left.pack(side="left", fill="both", expand=True)
    right = tk.Frame(parent, bg=BG)
    right.pack(side="left", fill="y", padx=(app.base, 0))

    img = Image.open(paths["lens_map"]).convert("RGB")
    scale = min(app.W * 0.50 / img.width, app.H * 0.40 / img.height)
    img = img.resize((int(img.width * scale), int(img.height * scale)), Image.LANCZOS)
    ph = app.keep_image(ImageTk.PhotoImage(img))
    tk.Label(left, image=ph, bg=BG).pack()
    app.helper_band(left, app.t("saved_to", path=Path(paths["session"]).name)).pack(fill="x", pady=int(app.base * 0.4))

    app.label(right, app.t("card_sms_label"), 1.0, True, wrap=int(app.W * 0.36)).pack(anchor="w")
    top = tk.Frame(right, bg=BG)
    top.pack(anchor="w", pady=int(app.base * 0.3))
    sms = tk.Text(top, height=5, width=22, wrap="char", font=(MONO_FONT, -int(app.base * 0.85), "bold"),
                  bg=PANEL, fg=FG, relief="flat", padx=10, pady=8, insertbackground=FG)
    sms.insert("1.0", paths["sms_text"])
    sms.configure(state="disabled")
    sms.pack(side="left", anchor="n")
    qr = _qr_photo(app, paths["sms_text"], int(app.H * 0.16))
    if qr is not None:
        qr_box = tk.Frame(top, bg=BG)
        qr_box.pack(side="left", padx=(int(app.base * 0.5), 0))
        tk.Label(qr_box, image=qr, bg=BG).pack()
        app.label(qr_box, app.t("qr_scan"), 0.75, fg=MUTED, wrap=int(app.H * 0.22)).pack()
    copied = app.label(right, "", 0.9, True, fg=GREEN)

    def copy():
        app.root.clipboard_clear()
        app.root.clipboard_append(paths["sms_text"])
        app.root.update()
        copied.configure(text="✓ " + app.t("copied"))

    buttons = tk.Frame(right, bg=BG)          # side by side, so the column fits at 1366x768
    buttons.pack(anchor="w", fill="x")
    app.button(buttons, " " + app.t("btn_copy"), copy, "primary", ICON["copy"], scale=1.0).pack(
        side="left", fill="x", expand=True)
    app.button(buttons, " " + app.t("btn_full_card"), lambda: app.full_card(paths["card"]), "secondary",
               ICON["card"], scale=1.0).pack(side="left", fill="x", expand=True, padx=(int(app.base * 0.4), 0))
    copied.pack(anchor="w", pady=int(app.base * 0.2))


def _qr_photo(app, text: str, px: int):
    """QR code of ``text`` as a Tk image (white quiet zone), or None if qrcode is not installed."""
    try:
        import qrcode
    except ImportError:
        return None
    img = qrcode.make(text, border=2).convert("RGB")
    img = img.resize((px, px), Image.NEAREST)
    return app.keep_image(ImageTk.PhotoImage(img))


def full_card(app, path: str) -> None:
    """Scrollable full card in its own window (mouse wheel or drag)."""
    top = tk.Toplevel(app.root, bg=BG)
    top.attributes("-fullscreen", bool(app.root.attributes("-fullscreen")))
    if not app.root.attributes("-fullscreen"):
        top.geometry(f"{app.W}x{app.H}+20+20")
    img = Image.open(path).convert("RGB")
    scale = min(1.0, (app.W * 0.9) / img.width)
    img = img.resize((int(img.width * scale), int(img.height * scale)), Image.LANCZOS)
    ph = ImageTk.PhotoImage(img)
    bar = tk.Frame(top, bg=BG)
    bar.pack(side="bottom", fill="x", pady=int(app.base * 0.5))
    app.button(bar, " " + app.t("btn_back"), top.destroy, "primary", ICON["back"]).pack()
    cv = tk.Canvas(top, bg=BG, highlightthickness=0, scrollregion=(0, 0, img.width, img.height))
    cv.pack(fill="both", expand=True)
    cv.create_image(app.W / 2, 0, image=ph, anchor="n")
    cv.image = ph
    cv.bind("<MouseWheel>", lambda e: cv.yview_scroll(-1 if e.delta > 0 else 1, "units"))
    cv.bind("<ButtonPress-1>", lambda e: cv.scan_mark(0, e.y))
    cv.bind("<B1-Motion>", lambda e: cv.scan_dragto(0, e.y, gain=1))
    top.bind("<Escape>", lambda e: top.destroy())


def next_person(app) -> None:
    app.worker.person = None
    app.session = None
    app.tasks = {}
    app.trials = {"near": [], "far": []}
    app.result = {}
    if isinstance(app.worker, DemoWorker):
        app.worker._used.clear()
        app.worker._trial_index = {"near": 0, "far": 0}
    app.show_language()
