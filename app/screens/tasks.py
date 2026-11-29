"""Step 4: pick daily tasks by picture and capture each one."""
from __future__ import annotations

import math
import tkinter as tk
from collections import Counter
from typing import List

from core import constants as C
from core.capture import TaskResult

from app.icons import ICON, TASKS, task_emoji
from app.ui.theme import BG, FG, GREEN, YELLOW
from app.ui.widgets import IconTile
from app.worker import DemoWorker, JobError

#: Pseudo task id of the "Done" tile in the grid.
DONE_TILE = "__done__"


def task_ids(app) -> List[str]:
    if isinstance(app.worker, DemoWorker):
        return list(dict.fromkeys(app.worker.task_ids()))
    return [tid for tid, _ in TASKS]


def task_label(app, task_id: str) -> str:
    text = app.t(f"task_{task_id}")
    return task_id if text == f"task_{task_id}" else text


def _distance_text(app, result: TaskResult) -> str:
    cm = result.median("distance_mm") / 10.0
    return app.t("distance_cm", cm=f"{cm:.0f}") if math.isfinite(cm) else ""


def show_tasks(app) -> None:
    f = app.new_screen("tasks", 4, app.t("tasks_title"), say=app.t("tasks_say"))
    if app.tasks:
        app.label(f, app.t("tasks_done_count", n=len(app.tasks)), 1.0, True, fg=GREEN).pack()
    grid = tk.Frame(f, bg=BG)
    grid.pack(expand=True)
    ids = app.task_ids()
    cells = ids + [DONE_TILE]
    cols = 4 if len(cells) > 3 else len(cells)
    rows = math.ceil(len(cells) / cols)
    gap = int(app.base * 0.4)
    size = int(min(app.W * 0.84 / cols, app.H * 0.58 / rows) - 2 * gap)
    app.tiles = {}
    for i, tid in enumerate(cells):
        if tid == DONE_TILE:
            tile = IconTile(grid, ICON["done"], app.t("btn_done"), size=size, font=app.font(1.0, True),
                            command=app.finish_tasks, badge="")
            tile.set_state("focused" if app.tasks else "idle")
        else:
            done = tid in app.tasks
            tile = IconTile(grid, task_emoji(tid), app.task_label(tid), size=size, font=app.font(1.0, True),
                            sub=_distance_text(app, app.tasks[tid]) if done else "", font_sub=app.font(0.85),
                            command=lambda t=tid: app.show_task_intro(t))
            tile.set_state("done" if done else "idle")
        tile.grid(row=i // cols, column=i % cols, padx=gap, pady=gap)
        app.tiles[tid] = tile
    app.actions((app.t("btn_done"), app.finish_tasks, "ok", ICON["done"]), back=app.show_zero)


def finish_tasks(app) -> None:
    if not app.tasks:
        app.prompt(app.t("tasks_need_one"))
        app.toast(app.t("tasks_need_one"))
        return
    app.show_focus("near")


def show_task_intro(app, task_id: str) -> None:
    label = app.task_label(task_id)
    f = app.new_screen("task_intro", 4, label, say=app.t("task_intro_say", task=label))
    app.instruction(f, app.t("task_intro_body")).pack(pady=(0, int(app.base * 0.4)))
    row = tk.Frame(f, bg=BG)
    row.pack(expand=True)
    tk.Label(row, image=app.photo(task_emoji(task_id), app.base * 6), bg=BG).pack(side="left", padx=app.base)
    lv = app.live_view(row, 0.6, 0.48, coach=True)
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
    lv = app.live_view(f, 0.8, 0.6, coach=True)
    lv.canvas.pack(pady=int(app.base * 0.3))
    lv.set_progress(None, seconds=C.CAPTURE_SECONDS)

    def cancel():
        app.worker.cancel()
        app.show_task_intro(task_id)

    app.actions(back=cancel)
    app.countdown(lambda: app.run_job("capture", lambda ok, v: app.done_capture(task_id, ok, v), task_id))


def done_capture(app, task_id: str, ok: bool, value) -> None:
    if ok and isinstance(value, TaskResult) and value.ok:
        app.tasks[task_id] = value
        f = app.new_screen("capture_ok", 4, app.t("capture_ok"), say=app.t("capture_ok_say"))
        row = tk.Frame(f, bg=BG)
        row.pack(expand=True)
        tk.Label(row, image=app.photo(task_emoji(task_id), app.base * 7, ICON["ok"]), bg=BG).pack(side="left")
        text = f"{app.task_label(task_id)}\n{_distance_text(app, value)}"
        tk.Label(row, text=text, font=app.font(2.4, True), fg=FG, bg=BG, justify="left").pack(
            side="left", padx=app.base * 2)
        app.actions((app.t("btn_next"), app.show_tasks, "primary", ICON["next"]))
        app.auto_advance(3500, app.show_tasks)
        return
    reason = app.failure_reason(value)
    f = app.new_screen("capture_fail", 4, app.task_label(task_id), say=app.t("capture_fail", reason=reason))
    tk.Label(f, image=app.photo(task_emoji(task_id), app.base * 6, ICON["fail"]), bg=BG).pack(pady=app.base)
    app.instruction(f, app.t("capture_fail", reason=reason)).pack()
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
