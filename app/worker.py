"""Camera worker threads for the app.

The worker owns the camera and the FaceTracker; the Tk thread never touches
them. It publishes the newest ``LiveFrame`` (polled by the UI) and runs
"jobs" (zero reference, task capture, focus trial) one at a time, posting
``(job_name, ok, value)`` to ``done`` when finished.

``DemoWorker`` has the same interface but replays a saved session JSON, so
the whole flow runs with no camera at all.
"""
from __future__ import annotations

import copy
import math
import queue
import threading
import time
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np

from core import constants as C
from core.camera import CameraCalibration, detect_a4, load_calibration, open_camera
from core.capture import PersonCalibration, Session, TaskResult, calibrate_person, capture_task, measure_frame
from core.focus_tests import FAR_LIMIT_MM, PointTrial, run_point_trial


class JobError(Exception):
    """A job finished without a usable result; ``code`` is a translation key."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(detail or code)
        self.code = code
        self.detail = detail


@dataclass
class LiveFrame:
    """What the UI draws. ``image`` is the UN-mirrored BGR frame (None in demo)."""

    image: Optional[np.ndarray] = None
    size: Tuple[int, int] = (1280, 720)
    found: bool = False
    ok: bool = False
    reason: str = "face_lost"
    distance_cm: float = float("nan")
    down_deg: float = float("nan")
    a4: Optional[Tuple[float, np.ndarray]] = None
    progress: Optional[float] = None
    #: Face bounding box in image pixels (x0, y0, x1, y1), None when unknown (no face, or demo).
    face_box: Optional[Tuple[float, float, float, float]] = None
    #: Mean grey level 0-255 of the face area, nan when unknown (used for the "more light" hint).
    brightness: float = float("nan")
    seq: int = 0


def face_box_and_brightness(frame: np.ndarray, landmarks_px: np.ndarray):
    """Face bounding box (image px) and the mean grey level of the face area (every 4th pixel)."""
    h, w = frame.shape[:2]
    x0, y0 = np.clip(landmarks_px.min(axis=0), 0, [w - 1, h - 1])
    x1, y1 = np.clip(landmarks_px.max(axis=0), 0, [w - 1, h - 1])
    crop = frame[int(y0):int(y1) + 1:4, int(x0):int(x1) + 1:4]
    if crop.size == 0:
        return (float(x0), float(y0), float(x1), float(y1)), float("nan")
    grey = crop.mean(axis=2) if crop.ndim == 3 else crop
    return (float(x0), float(y0), float(x1), float(y1)), float(grey.mean())


class BaseWorker:
    demo = False

    def __init__(self) -> None:
        self.done: "queue.Queue[tuple]" = queue.Queue()
        self.ready = False
        self.error = ""
        self.cam: Optional[CameraCalibration] = None
        self.person: Optional[PersonCalibration] = None
        self.size: Tuple[int, int] = (1280, 720)
        self.mode = "preview"           # "preview" | "a4"
        self.limit_flag = threading.Event()  # "never clear" / "still clear" button
        self._cancel = threading.Event()
        self._quit = threading.Event()
        self._jobs: "queue.Queue[tuple]" = queue.Queue()
        self._lock = threading.Lock()
        self._latest: Optional[LiveFrame] = None
        self._seq = 0
        self.busy = False
        self._thread = threading.Thread(target=self._main, daemon=True, name=type(self).__name__)

    # -- UI side -------------------------------------------------------------
    def start(self) -> "BaseWorker":
        self._thread.start()
        return self

    def stop(self) -> None:
        self._quit.set()
        self._cancel.set()

    def latest(self) -> Optional[LiveFrame]:
        with self._lock:
            return self._latest

    def submit(self, name: str, *args) -> None:
        """Queue a job: "zero", "capture"(task_id, seconds), "trial"(kind, stop)."""
        self._cancel.clear()
        self.limit_flag.clear()
        self.busy = True
        self._jobs.put((name, args))

    def cancel(self) -> None:
        self._cancel.set()

    # -- worker side ---------------------------------------------------------
    def _publish(self, lf: LiveFrame) -> None:
        self._seq += 1
        lf.seq = self._seq
        with self._lock:
            self._latest = lf

    def _main(self) -> None:
        try:
            self._init()
            self.ready = True
        except Exception as exc:  # camera missing, model missing, ...
            self.error = str(exc)
            return
        while not self._quit.is_set():
            try:
                name, args = self._jobs.get_nowait()
            except queue.Empty:
                self._idle()
                continue
            try:
                value = getattr(self, f"_job_{name}")(*args)
                self.done.put((name, True, value))
            except JobError as exc:
                self.done.put((name, False, exc))
            except Exception as exc:
                self.done.put((name, False, JobError("reason_other", repr(exc))))
            finally:
                self.busy = False
        self._close()

    def _init(self) -> None: ...
    def _idle(self) -> None: ...
    def _close(self) -> None: ...


class LiveWorker(BaseWorker):
    """Real camera + MediaPipe."""

    def __init__(self, camera_index: int = 0) -> None:
        super().__init__()
        self.camera_index = camera_index
        self.cap = None
        self.tracker = None

    def _init(self) -> None:
        from core.landmarks import FaceTracker

        self.cap, w, h = open_camera(self.camera_index)
        self.size = (w, h)
        self.cam = load_calibration(self.camera_index, w, h)
        self.tracker = FaceTracker()

    def _close(self) -> None:
        if self.cap is not None:
            self.cap.release()
        if self.tracker is not None:
            self.tracker.close()

    def _frame(self, frame, obs, m=None, progress=None, distance_mm=None) -> LiveFrame:
        lf = LiveFrame(image=frame, size=self.size, found=obs.found, ok=obs.quality.ok, reason=obs.quality.reason,
                       progress=progress)
        if obs.found and obs.landmarks_px is not None:
            lf.face_box, lf.brightness = face_box_and_brightness(frame, obs.landmarks_px)
        if m is None and self.person is not None and self.cam is not None and obs.found:
            m = measure_frame(obs, self.cam, self.person)
        if m is not None:
            lf.distance_cm = m.distance_mm / 10.0
            lf.down_deg = m.value("vertical_deg")
        if distance_mm is not None and math.isfinite(distance_mm):
            lf.distance_cm = distance_mm / 10.0
        return lf

    def _idle(self) -> None:
        ok, frame = self.cap.read()
        if not ok or frame is None:
            time.sleep(0.01)
            return
        obs = self.tracker.process(frame)
        lf = self._frame(frame, obs)
        if self.mode == "a4":
            lf.a4 = detect_a4(frame)
        self._publish(lf)

    def _job_zero(self, seconds: float = C.CALIBRATION_SECONDS):
        good, start = [], time.monotonic()
        while time.monotonic() - start < seconds and not self._cancel.is_set():
            ok, frame = self.cap.read()
            if not ok or frame is None:
                continue
            obs = self.tracker.process(frame)
            if obs.found and obs.quality.ok:
                good.append(obs)
            self._publish(self._frame(frame, obs, progress=(time.monotonic() - start) / seconds))
        if len(good) < C.MIN_VALID_FRAMES:
            raise JobError("zero_fail", f"{len(good)} good frames")
        return calibrate_person(good, self.cam)

    def _job_capture(self, task_id: str, seconds: float = C.CAPTURE_SECONDS) -> TaskResult:
        def on_frame(frame, obs, m, elapsed):
            self._publish(self._frame(frame, obs, m, progress=elapsed / seconds))
            return not self._cancel.is_set()

        return capture_task(task_id, seconds, source=self.cap, tracker=self.tracker, cam=self.cam,
                            person=self.person, on_frame=on_frame)

    def _job_trial(self, kind: str, stop) -> PointTrial:
        def on_frame(frame, obs, m, distance_mm, elapsed):
            self._publish(self._frame(frame, obs, m, distance_mm=distance_mm))
            if self._cancel.is_set():
                return "abort"
            if self.limit_flag.is_set():
                return "limit"
            return None

        return run_point_trial(kind, source=self.cap, tracker=self.tracker, cam=self.cam, person=self.person,
                               stop=stop, on_frame=on_frame)


class DemoWorker(BaseWorker):
    """Replays a saved session: no camera, same timing and screens.

    Args:
        session: the saved Session to replay (tasks, person, focus notes).
        speed: time compression (1 = real time; tests use more).
    """

    demo = True

    def __init__(self, session: Session, speed: float = 1.0) -> None:
        super().__init__()
        self.session = session
        self.speed = float(speed)
        self.cam = session.camera
        self.size = (session.camera.width, session.camera.height)
        self._used: List[int] = []
        self._trial_index = {"near": 0, "far": 0}
        self._pose_cm = 50.0
        focus = session.notes.get("focus_tests") or {}
        self._trials: Dict[str, List[PointTrial]] = {
            "near": [PointTrial.from_dict(t) for t in focus.get("near_point", {}).get("trials", [])],
            "far": [PointTrial.from_dict(t) for t in focus.get("far_point", {}).get("trials", [])],
        }

    @property
    def has_focus_data(self) -> bool:
        return bool(self._trials["near"] or self._trials["far"])

    def task_ids(self) -> List[str]:
        """Names of the saved, successful tasks (shown as the task buttons)."""
        return [t.name for t in self.session.tasks if t.ok]

    def _sleep(self, seconds: float) -> None:
        time.sleep(seconds / self.speed)

    def _idle(self) -> None:
        wobble = 0.4 * math.sin(time.monotonic() * 1.3)
        self._publish(LiveFrame(size=self.size, found=True, ok=True, reason="ok", distance_cm=self._pose_cm + wobble))
        self._sleep(1 / 30)

    def _run_timed(self, seconds: float, distance_at: Callable[[float], float]) -> bool:
        """Publish frames for ``seconds``; return False if cancelled."""
        start = time.monotonic()
        while True:
            frac = (time.monotonic() - start) * self.speed / seconds
            if frac >= 1.0:
                return True
            if self._cancel.is_set():
                return False
            self._pose_cm = distance_at(frac)
            self._publish(LiveFrame(size=self.size, found=True, ok=True, reason="ok",
                                    distance_cm=self._pose_cm, progress=frac))
            self._sleep(1 / 30)

    def _job_zero(self, seconds: float = C.CALIBRATION_SECONDS):
        if self.session.person is None:
            raise JobError("zero_fail", "demo session has no person calibration")
        self._run_timed(seconds, lambda f: 50.0)
        return self.session.person

    def _job_capture(self, task_id: str, seconds: float = C.CAPTURE_SECONDS) -> TaskResult:
        ok_tasks = [(i, t) for i, t in enumerate(self.session.tasks) if t.ok]
        pick = next(((i, t) for i, t in ok_tasks if t.name == task_id and i not in self._used), None) \
            or next(((i, t) for i, t in ok_tasks if t.name == task_id), None)
        if pick is None:
            raise JobError("reason_other", f"no saved task '{task_id}' in the demo session")
        i, task = pick
        self._used.append(i)
        target = task.median("distance_mm") / 10.0
        if not self._run_timed(seconds, lambda f: target + 0.6 * math.sin(f * 12)):
            raise JobError("reason_other", "cancelled")
        return copy.deepcopy(task)

    def _job_trial(self, kind: str, stop) -> PointTrial:
        trials = self._trials.get(kind) or []
        if not trials:
            raise JobError("reason_other", f"no saved {kind} trials")
        saved = trials[self._trial_index[kind] % len(trials)]
        self._trial_index[kind] += 1
        start_cm = 45.0 if kind == "near" else 30.0
        end_cm = saved.distance_mm / 10.0 if saved.distance_mm else (FAR_LIMIT_MM / 10.0 if kind == "far" else 70.0)
        stop.arm()
        start = time.monotonic()
        duration = 3.0
        while True:
            frac = min(1.0, (time.monotonic() - start) * self.speed / duration)
            self._pose_cm = start_cm + (end_cm - start_cm) * frac
            self._publish(LiveFrame(size=self.size, found=True, ok=True, reason="ok", distance_cm=self._pose_cm))
            if self._cancel.is_set():
                return PointTrial("aborted")
            if self.limit_flag.is_set():
                return PointTrial("limit", self._pose_cm * 10.0, "key")
            signal = stop.poll()
            if signal:
                return PointTrial("stop", self._pose_cm * 10.0, signal)
            if frac >= 1.0:
                return copy.deepcopy(saved)
            self._sleep(1 / 30)
