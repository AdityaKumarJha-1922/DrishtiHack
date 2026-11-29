"""Step 4: pick daily tasks by picture and capture each one."""
from __future__ import annotations

import math
import tkinter as tk
from collections import Counter
from typing import List

from app.icons import ICON, TASKS, task_emoji
from app.ui.theme import BG, DARK, FG, GREEN, PANEL, YELLOW
from app.worker import DemoWorker, JobError
from core.capture import TaskResult


def task_ids(app) -> List[str]:
    if isinstance(app.worker, DemoWorker):
        return list(dict.fromkeys(app.worker.task_ids()))
    return [tid for tid, _ in TASKS]


def task_label(app, task_id: str) -> str:
    text = app.t(f"task_{task_id}")
    return task_id if text == f"task_{task_id}" else text


def show_tasks(app) -> None:
    f = app.new_screen("tasks", 4, app.t("tasks_title"), say=app.t("tasks_say"))
    grid = tk.Frame(f, bg=BG)
    grid.pack(pady=app.base * 0.5)
    ids = app.task_ids()
    cols = 4 if len(ids) > 3 else max(len(ids), 1)
    rows = math.ceil(len(ids) / cols)
    icon = min(app.W / (cols * 2.4), (app.H * 0.52) / (rows * 1.6))
    for i, tid in enumerate(ids):
        badge = "✅" if tid in app.tasks else ""
        b = tk.Button(grid, text=app.task_label(tid), image=app.photo(task_emoji(tid), icon, badge),
                      compound="top", command=lambda t=tid: app.show_task_intro(t),
                      font=app.font(1.0, True), bg=PANEL, fg=FG, activebackground=YELLOW,
                      activeforeground=DARK, relief="flat", bd=0, takefocus=0, cursor="hand2",
                      padx=int(app.base * 0.6), pady=int(app.base * 0.3),
                      highlightthickness=4, highlightbackground=GREEN if badge else PANEL)
        b.grid(row=i // cols, column=i % cols, padx=int(app.base * 0.4), pady=int(app.base * 0.4), sticky="nsew")
    app.actions((app.t("btn_done"), app.finish_tasks, "ok", ICON["done"]), back=app.show_zero)


def finish_tasks(app) -> None:
    if not app.tasks:
        app.prompt(app.t("tasks_need_one"))
        app.body_flash(app.t("tasks_need_one"))
        return
    app.show_focus("near")


def show_task_intro(app, task_id: str) -> None:
    label = app.task_label(task_id)
    f = app.new_screen("task_intro", 4, label, app.t("task_intro_body"), app.t("task_intro_say", task=label))
    row = tk.Frame(f, bg=BG)
    row.pack()
    tk.Label(row, image=app.photo(task_emoji(task_id), app.base * 6), bg=BG).pack(side="left", padx=app.base)
    lv = app.live_view(row, 0.6, 0.5)
    lv.canvas.pack(side="left")
    app.actions((app.t("btn_start"), lambda: app.start_capture(task_id), "primary", ICON["eye"]),
                back=app.show_tasks)


def start_capture(app, task_id: str) -> None:
    if app.worker.busy:
        return
    f = app.new_screen("capture", 4, say=app.t("capture_say"))
    top = tk.Frame(f, bg=BG)
    top.pack(pady=(int(app.base * 0.3), 0))
    tk.Label(top, image=app.photo(ICON["up"], app.base * 2.6), bg=BG).pack(side="left")
    app.label(top, app.t("capture_hold"), 1.6, True, fg=YELLOW).pack(side="left", padx=app.base)
    tk.Label(top, image=app.photo(ICON["up"], app.base * 2.6), bg=BG).pack(side="left")
    lv = app.live_view(f, 0.8, 0.62)
    lv.canvas.pack(pady=int(app.base * 0.3))
    lv.set_big("")

    def cancel():
        app.worker.cancel()
        app.show_task_intro(task_id)

    app.actions(back=cancel)
    app.run_job("capture", lambda ok, v: app.done_capture(task_id, ok, v), task_id)


def done_capture(app, task_id: str, ok: bool, value) -> None:
    if ok and isinstance(value, TaskResult) and value.ok:
        app.tasks[task_id] = value
        f = app.new_screen("capture_ok", 4, app.t("capture_ok"), say=app.t("capture_ok_say"))
        row = tk.Frame(f, bg=BG)
        row.pack(pady=app.base)
        tk.Label(row, image=app.photo(task_emoji(task_id), app.base * 6, "✅"), bg=BG).pack(side="left")
        cm = value.median("distance_mm") / 10.0
        app.label(row, f"{app.task_label(task_id)}\n{app.t('distance_cm', cm=f'{cm:.0f}')}", 1.8, True).pack(
            side="left", padx=app.base * 2)
        app.actions((app.t("btn_next"), app.show_tasks, "primary", ICON["next"]))
        app.later(3500, app.show_tasks)
        return
    reason = app.failure_reason(value)
    text = app.t("capture_fail", reason=reason)
    f = app.new_screen("capture_fail", 4, text)
    tk.Label(f, image=app.photo(task_emoji(task_id), app.base * 6, "❌"), bg=BG).pack(pady=app.base)
    app.actions((app.t("btn_retry"), lambda: app.start_capture(task_id), "primary", ICON["eye"]),
                back=app.show_tasks)


def failure_reason(app, value) -> str:
    key = "reason_other"
    if isinstance(value, TaskResult) and value.rejected:
        key = "reason_" + Counter(value.rejected).most_common(1)[0][0]
    elif isinstance(value, JobError):
        key = value.code if value.code.startswith("reason_") else "reason_other"
    text = app.t(key)
    return app.t("reason_other") if text == key else text
