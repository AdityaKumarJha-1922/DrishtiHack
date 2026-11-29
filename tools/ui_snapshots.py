"""Screenshot every screen of the patient app, in every language and size (demo mode, no camera).

    .venv\\Scripts\\python.exe tools\\ui_snapshots.py
    .venv\\Scripts\\python.exe tools\\ui_snapshots.py --langs hi --sizes 1366x768 --only tasks,card

Output: data/ui_snapshots/<lang>_<WxH>_<NN>_<screen>.png (data/ is gitignored).

How it works: the app runs in demo mode (DemoWorker replays
app/demo/demo_session.json) in a borderless window at the top-left of the
screen, is driven through the flow the same way tests/test_app.py does, and
each screen is grabbed from the screen. The window briefly covers the desktop;
don't use the mouse or keyboard while it runs. Speech is silent.

States that the demo flow never reaches by itself (camera error, the helper's
camera-setup screens, a failed capture, a failed report) are produced by
calling the screen functions directly with made-up inputs.

Windows only for now (uses PIL.ImageGrab and Windows DPI awareness).
"""
from __future__ import annotations

import argparse
import os
import sys
import time
import traceback
from pathlib import Path
from typing import Callable, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PIL import ImageGrab  # noqa: E402

from app.main import DEMO_SESSION, NayanApp, make_root  # noqa: E402
from app.tts import SilentSpeaker  # noqa: E402
from app.worker import DemoWorker  # noqa: E402
from core.capture import Session, TaskResult  # noqa: E402

DEFAULT_OUT = ROOT / "data" / "ui_snapshots"


class Snapper:
    def __init__(self, lang: str, size: Tuple[int, int], out: Path, only: Optional[set], speed: float) -> None:
        self.lang, self.size, self.out, self.only = lang, size, out, only
        self.count = 0
        self.saved: List[str] = []
        self.root = make_root()
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.worker = DemoWorker(Session.load(str(DEMO_SESSION)), speed=speed).start()
        self.app = NayanApp(self.root, self.worker, SilentSpeaker(), out_dir=str(out / "_session"), size=size,
                            fullscreen=False, demo_source=str(DEMO_SESSION), countdown_ms=400)
        self.root.geometry(f"{size[0]}x{size[1]}+0+0")

    # -- helpers ---------------------------------------------------------------
    def pump(self, cond: Callable[[], bool] = lambda: False, timeout: float = 0.4) -> bool:
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            self.root.update()
            if cond():
                return True
            time.sleep(0.01)
        return cond()

    def wait_screen(self, name: str, timeout: float = 20.0) -> None:
        if not self.pump(lambda: self.app.screen_name == name, timeout):
            raise RuntimeError(f"expected screen '{name}', got '{self.app.screen_name}'")

    def grab_window(self, win, name: str, settle: float = 0.5) -> None:
        self.count += 1
        if self.only and name not in self.only:
            return
        self.pump(timeout=settle)       # let the screen settle and the live view draw
        win.update()
        x, y = win.winfo_rootx(), win.winfo_rooty()
        img = ImageGrab.grab(bbox=(x, y, x + win.winfo_width(), y + win.winfo_height()), all_screens=True)
        path = self.out / f"{self.lang}_{self.size[0]}x{self.size[1]}_{self.count:02d}_{name}.png"
        img.save(path)
        self.saved.append(path.name)

    def snap(self, name: Optional[str] = None, settle: float = 0.5) -> None:
        self.grab_window(self.root, name or self.app.screen_name, settle)

    # -- the flow --------------------------------------------------------------
    def run(self) -> None:
        app, w = self.app, self.worker
        self.pump(timeout=0.5)
        self.snap("language")

        # Helper-only and error states of the camera step (not reached in demo mode by themselves).
        app.choose_language(next(l for l in app.languages if l.code == self.lang))
        w.error = "Cannot open camera index 0"
        app.show_camera()
        self.snap("camera_error")
        w.error = ""
        w.demo = False                    # pretend a live camera, so the helper screens render
        app.show_a4_distance()
        self.snap("a4_distance")
        app.show_a4(40)
        self.snap("a4")
        w.mode = "preview"
        w.demo = True

        app.show_camera()                 # demo: straight on to the Look step
        self.wait_screen("zero")
        self.snap("zero")
        app.primary_cmd()
        self.pump(timeout=0.15)
        self.snap("zero_countdown", settle=0.02)
        self.wait_screen("zero_ok")
        self.snap("zero_ok", settle=0.2)
        app.show_tasks()
        self.snap("tasks_empty")
        app.finish_tasks()                # refused: shows the "do one task first" toast
        self.snap("tasks_need_one", settle=0.3)

        task_ids = app.task_ids()
        for i, tid in enumerate(task_ids):
            app.show_task_intro(tid)
            if i == 0:
                self.snap("task_intro")
            app.primary_cmd()
            if i == 0:
                self.pump(lambda: w.busy, 5)
                self.pump(timeout=0.2)
                self.snap("capture", settle=0.02)
            self.wait_screen("capture_ok")
            if i == 0:
                self.snap("capture_ok", settle=0.2)
        app.show_tasks()
        self.snap("tasks_done")
        failed = TaskResult(name=task_ids[0], ok=False, rejected={"head_yaw": 40, "blink": 5})
        app.done_capture(task_ids[0], True, failed)
        self.snap("capture_fail")

        for kind in ("near", "far"):
            for n in range(3):
                app.show_focus(kind)
                if n == 0:
                    self.snap(f"{kind}_intro")
                app.primary_cmd()
                if n == 0:
                    self.pump(lambda: w.busy, 5)
                    self.pump(timeout=0.1)
                    self.snap(f"{kind}_trial", settle=0.02)   # while the trial runs (STOP visible)
                self.pump(lambda: len(app.trials[kind]) == n + 1, 20)
        self.pump(lambda: app.screen_name in ("card", "card_wait"), 10)
        if app.screen_name == "card_wait":
            self.snap("card_wait", settle=0.02)   # the report renders in ~1 s; grab before it replaces this
        self.wait_screen("card", 60)
        self.snap("card")
        app.show_result_tab("doctor")
        self.snap("card_doctor")

        app.full_card(app.result["card"])
        self.pump(timeout=0.6)
        top = self.root.winfo_children()[-1]
        top.overrideredirect(True)
        top.geometry(f"{self.size[0]}x{self.size[1]}+0+0")
        top.attributes("-topmost", True)
        self.grab_window(top, "full_card")
        top.destroy()

        app.display_card({"error": "RuntimeError('example: report could not be written')"})
        self.snap("card_error")
        app.show_tasks()
        app.open_helper()
        self.snap("helper_panel")
        app.close_helper()

    def close(self) -> None:
        try:
            self.app.quit(confirm=False)
        except Exception:
            pass


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--langs", default="", help="comma-separated language codes (default: all in app/lang)")
    ap.add_argument("--sizes", default="1366x768,1920x1080", help="comma-separated WxH")
    ap.add_argument("--only", default="", help="comma-separated screen names to save (default: all)")
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    ap.add_argument("--speed", type=float, default=4.0, help="demo replay speed")
    args = ap.parse_args()

    from app.i18n import available_languages

    langs = [c for c in args.langs.split(",") if c] or [l.code for l in available_languages()]
    sizes = [tuple(int(v) for v in s.lower().split("x")) for s in args.sizes.split(",") if s]
    only = {s for s in args.only.split(",") if s} or None
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    failures = 0
    for lang in langs:
        for size in sizes:
            snapper = Snapper(lang, size, out, only, args.speed)
            try:
                snapper.run()
                print(f"{lang} {size[0]}x{size[1]}: {len(snapper.saved)} screens")
            except Exception:
                failures += 1
                print(f"{lang} {size[0]}x{size[1]}: FAILED after {len(snapper.saved)} screens")
                traceback.print_exc()
            finally:
                snapper.close()
    print(f"Saved to {out}")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
