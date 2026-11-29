"""Step 6: save the session, render the report, show the card and the SMS."""
from __future__ import annotations

import os
import threading
import tkinter as tk
from pathlib import Path
from typing import Dict

from PIL import Image, ImageTk

from app.icons import ICON
from app.ui.theme import BG, FG, GREEN, MONO_FONT, MUTED, PANEL, YELLOW
from app.worker import DemoWorker
from core.capture import Session
from core.focus_tests import VoskStopSignal, build_focus_profile, write_to_session
from core.report import write_report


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


def build_outputs(app) -> Dict[str, str]:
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
    app.result = paths
    return paths


def display_card(app, box: dict) -> None:
    if "error" in box:
        f = app.new_screen("card_error", 6, app.t("reason_other"))
        app.label(f, box["error"], 0.6, fg=MUTED).pack()
        app.actions((app.t("btn_retry"), app.show_card, "primary", ICON["card"]), back=app.show_tasks)
        return
    paths = box["paths"]
    f = app.new_screen("card", 6, app.t("card_title"), say=app.t("card_say"))
    body = tk.Frame(f, bg=BG)
    body.pack(fill="both", expand=True, padx=app.base)
    left = tk.Frame(body, bg=BG)
    left.pack(side="left", fill="both", expand=True)
    right = tk.Frame(body, bg=BG)
    right.pack(side="left", fill="y", padx=(app.base, 0))

    img = Image.open(paths["lens_map"]).convert("RGB")
    max_w, max_h = app.W * 0.56, app.H * 0.52
    scale = min(max_w / img.width, max_h / img.height)
    img = img.resize((int(img.width * scale), int(img.height * scale)), Image.LANCZOS)
    ph = ImageTk.PhotoImage(img)
    app.keep_image(ph)
    tk.Label(left, image=ph, bg=BG).pack()
    app.label(left, app.t("disclaimer"), 0.9, True, fg=YELLOW).pack(pady=(int(app.base * 0.4), 0))

    app.label(right, app.t("card_sms_label"), 1.0, True, wrap=int(app.W * 0.36)).pack(anchor="w")
    sms = tk.Text(right, height=5, width=26, wrap="char", font=(MONO_FONT, -int(app.base * 0.95), "bold"),
                  bg=PANEL, fg=FG, relief="flat", padx=12, pady=10, insertbackground=FG)
    sms.insert("1.0", paths["sms_text"])
    sms.configure(state="disabled")
    sms.pack(anchor="w", pady=int(app.base * 0.4))
    copied = app.label(right, "", 0.9, True, fg=GREEN)

    def copy():
        app.root.clipboard_clear()
        app.root.clipboard_append(paths["sms_text"])
        app.root.update()
        copied.configure(text="✓ " + app.t("copied"))

    app.button(right, " " + app.t("btn_copy"), copy, "primary", ICON["copy"]).pack(anchor="w", fill="x")
    copied.pack(anchor="w", pady=int(app.base * 0.2))
    app.button(right, " " + app.t("btn_full_card"), lambda: app.full_card(paths["card"]), "secondary",
               ICON["card"]).pack(anchor="w", fill="x")
    app.label(right, app.t("saved_to", path=Path(paths["session"]).name), 0.55, fg=MUTED,
              wrap=int(app.W * 0.36)).pack(anchor="w", pady=int(app.base * 0.4))
    app.actions((app.t("btn_new"), app.next_person, "primary", ICON["new"]))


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
