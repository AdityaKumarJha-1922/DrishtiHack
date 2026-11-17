"""Per-person calibration, per-frame measurement, task capture and Session.

Data flow (frames and units as defined in core/gaze.py):

    frame --FaceTracker.process--> FaceObservation            (pixels)
    ~1 s of observations --calibrate_person--> PersonCalibration
    observation --measure_frame--> FrameMeasurement           (mm, degrees)
    5 s of measurements --summarise_task--> TaskResult        (medians, IQR)
    Session = camera calibration + person calibration + tasks -> JSON
"""
from __future__ import annotations

import json
import os
import time
from collections import Counter
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Optional

import numpy as np

from . import constants as C
from .camera import CameraCalibration, default_data_dir
from .distance import DistanceModel, demand_dioptres, fit_distance_model, track_eyes
from .gaze import EyeGaze, GazeReference, compute_eye_gaze, normalise, primary_gaze_from_eyes
from .landmarks import EYES, FaceObservation

#: Quantities summarised (median + IQR) in every TaskResult, in this order.
QUANTITIES = (
    "distance_mm",
    "demand_D",
    "vertical_deg",          # mean of both eyes
    "R_vertical_deg", "R_horizontal_deg", "R_lens_drop_mm", "R_lens_nasal_mm",
    "L_vertical_deg", "L_horizontal_deg", "L_lens_drop_mm", "L_lens_nasal_mm",
    "head_yaw_deg", "head_pitch_deg", "head_roll_deg",
)


# --------------------------------------------------------------------------
# Person calibration (Stage A distance model + zero-reference gaze)
# --------------------------------------------------------------------------

@dataclass
class PersonCalibration:
    """Everything learned from the zero-reference step.

    Precondition of the step: camera at eye level, glasses off, subject
    looking straight ahead into the camera for ~1 s.

    Attributes:
        distance: per-person rigid distance model (core/distance.py).
        gaze: primary-gaze reference (core/gaze.py).
        ear_open: median open-eye aspect ratio during calibration.
        created: ISO timestamp.
    """

    distance: DistanceModel
    gaze: GazeReference
    ear_open: float = float("nan")
    created: str = ""

    def to_dict(self) -> dict:
        return {
            "distance": self.distance.to_dict(),
            "gaze": self.gaze.to_dict(),
            "ear_open": _clean(self.ear_open),
            "created": self.created,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "PersonCalibration":
        return cls(
            distance=DistanceModel.from_dict(d["distance"]),
            gaze=GazeReference.from_dict(d["gaze"]),
            ear_open=float("nan") if d.get("ear_open") is None else float(d["ear_open"]),
            created=d.get("created", ""),
        )


def calibrate_person(
    observations: Iterable[FaceObservation],
    cam: CameraCalibration,
    setback_mm: float = C.CANTHUS_SETBACK_MM,
) -> PersonCalibration:
    """Zero-reference step: fit the distance model and the primary gaze.

    Args:
        observations: ~1 s of frames (invalid ones are ignored).
        cam: camera intrinsics.
        setback_mm: corner setback assumption (see core/distance.py).

    Raises:
        ValueError: no valid frame.
    """
    good = [o for o in observations if o.found and o.quality.ok]
    model = fit_distance_model(good, cam, setback_mm)
    primaries, ears = [], []
    for obs in good:
        track = track_eyes(obs, cam, model)
        primaries.append(primary_gaze_from_eyes(
            track.eye_position_cam["R"], track.eye_position_cam["L"], obs.head_rotation))
        ears.append(min(obs.ear["R"], obs.ear["L"]))
    primary = normalise(np.median(np.array(primaries), axis=0))
    return PersonCalibration(
        distance=model,
        gaze=GazeReference(primary),
        ear_open=float(np.median(ears)),
        created=time.strftime("%Y-%m-%dT%H:%M:%S"),
    )


# --------------------------------------------------------------------------
# Per-frame measurement
# --------------------------------------------------------------------------

@dataclass
class FrameMeasurement:
    """All quantities for one frame.

    Attributes:
        timestamp_ms: frame time.
        valid: frame passed the quality gates.
        reason: "ok", "face_lost", "head_yaw", "blink", "blur" or "no_frame".
        distance_mm: camera to iris centre, mean of both eyes.
        demand_D: focusing demand, 1000 / distance_mm.
        eyes: "R"/"L" -> EyeGaze (angles, lens point, 3D positions).
        head_yaw_deg / head_pitch_deg / head_roll_deg: head pose vs camera.
        ear_min: smaller eye aspect ratio of the two eyes.
        blur_var: Laplacian variance of the face crop (None if unknown).
    """

    timestamp_ms: int = 0
    valid: bool = False
    reason: str = "face_lost"
    distance_mm: float = float("nan")
    demand_D: float = float("nan")
    eyes: Dict[str, EyeGaze] = field(default_factory=dict)
    head_yaw_deg: float = float("nan")
    head_pitch_deg: float = float("nan")
    head_roll_deg: float = float("nan")
    ear_min: float = float("nan")
    blur_var: Optional[float] = None

    def value(self, quantity: str) -> float:
        """Look up one of ``QUANTITIES`` (nan if unavailable)."""
        if quantity in ("distance_mm", "demand_D", "head_yaw_deg", "head_pitch_deg", "head_roll_deg"):
            return float(getattr(self, quantity))
        if not self.eyes:
            return float("nan")
        if quantity == "vertical_deg":
            return 0.5 * (self.eyes["R"].vertical_deg + self.eyes["L"].vertical_deg)
        eye, name = quantity.split("_", 1)
        return float(getattr(self.eyes[eye], name))


def measure_frame(
    obs: FaceObservation, cam: CameraCalibration, person: PersonCalibration
) -> FrameMeasurement:
    """Measure one frame. Values are filled whenever a face is found, even if
    the frame fails a quality gate (``valid`` False), so a live view can still
    show numbers; only valid frames may enter statistics."""
    if not obs.found:
        return FrameMeasurement(timestamp_ms=obs.timestamp_ms, valid=False, reason="face_lost")
    track = track_eyes(obs, cam, person.distance)
    eyes = {
        eye: compute_eye_gaze(eye, track.eye_position_cam[eye], obs.head_rotation, person.gaze)
        for eye in EYES
    }
    return FrameMeasurement(
        timestamp_ms=obs.timestamp_ms,
        valid=obs.quality.ok,
        reason=obs.quality.reason,
        distance_mm=track.distance_mm,
        demand_D=demand_dioptres(track.distance_mm),
        eyes=eyes,
        head_yaw_deg=obs.head_yaw_deg,
        head_pitch_deg=obs.head_pitch_deg,
        head_roll_deg=obs.head_roll_deg,
        ear_min=min(obs.ear["R"], obs.ear["L"]),
        blur_var=obs.blur_var,
    )


# --------------------------------------------------------------------------
# Task result
# --------------------------------------------------------------------------

@dataclass
class TaskResult:
    """Summary of one captured task (e.g. "sewing", 5 s).

    Attributes:
        name: task label.
        ok: True if enough valid frames were collected.
        failure_reason: empty if ok, otherwise a human-readable explanation.
        n_frames / n_valid / valid_fraction: frame accounting.
        duration_s: wall-clock capture length.
        rejected: rejection reason -> number of frames.
        stats: quantity -> {"median", "q1", "q3", "iqr"} over valid frames
            (keys: ``QUANTITIES``). Empty if there were no valid frames.
        lens_points: "R"/"L" -> list of [nasal_mm, drop_mm] per valid frame
            (x = toward nose, y = downward) for heat-map rendering.
        created: ISO timestamp.
    """

    name: str
    ok: bool
    failure_reason: str = ""
    n_frames: int = 0
    n_valid: int = 0
    valid_fraction: float = 0.0
    duration_s: float = 0.0
    rejected: Dict[str, int] = field(default_factory=dict)
    stats: Dict[str, Dict[str, float]] = field(default_factory=dict)
    lens_points: Dict[str, List[List[float]]] = field(default_factory=lambda: {"R": [], "L": []})
    created: str = ""

    def median(self, quantity: str) -> float:
        """Median of a quantity (nan if absent)."""
        v = self.stats.get(quantity, {}).get("median")
        return float("nan") if v is None else float(v)

    def to_dict(self) -> dict:
        return _clean({
            "name": self.name,
            "ok": self.ok,
            "failure_reason": self.failure_reason,
            "n_frames": self.n_frames,
            "n_valid": self.n_valid,
            "valid_fraction": self.valid_fraction,
            "duration_s": self.duration_s,
            "rejected": dict(self.rejected),
            "stats": self.stats,
            "lens_points": self.lens_points,
            "created": self.created,
        })

    @classmethod
    def from_dict(cls, d: dict) -> "TaskResult":
        return cls(
            name=d["name"],
            ok=bool(d["ok"]),
            failure_reason=d.get("failure_reason", ""),
            n_frames=int(d.get("n_frames", 0)),
            n_valid=int(d.get("n_valid", 0)),
            valid_fraction=float(d.get("valid_fraction", 0.0)),
            duration_s=float(d.get("duration_s", 0.0)),
            rejected={k: int(v) for k, v in d.get("rejected", {}).items()},
            stats=d.get("stats", {}),
            lens_points=d.get("lens_points", {"R": [], "L": []}),
            created=d.get("created", ""),
        )


def apply_relative_gates(frames: List[FrameMeasurement]) -> None:
    """Capture-level blink/blur gates, relative to the capture's own medians.

    A blink is a dip of the eye aspect ratio below EAR_BLINK_REL x the median
    of this capture (so steady downgaze, which lowers EAR, is not a blink);
    motion blur is a dip of sharpness below BLUR_LAPLACIAN_REL x the median.
    Modifies ``valid``/``reason`` of currently valid frames in place.
    """
    seen = [f for f in frames if f.reason != "face_lost" and f.reason != "no_frame"]
    if not seen:
        return
    ear_med = float(np.nanmedian([f.ear_min for f in seen]))
    blurs = [f.blur_var for f in seen if f.blur_var is not None]
    blur_med = float(np.median(blurs)) if blurs else None
    for f in frames:
        if not f.valid:
            continue
        if f.ear_min < C.EAR_BLINK_REL * ear_med:
            f.valid, f.reason = False, "blink"
        elif blur_med is not None and f.blur_var is not None and f.blur_var < C.BLUR_LAPLACIAN_REL * blur_med:
            f.valid, f.reason = False, "blur"


def summarise_task(
    name: str, frames: List[FrameMeasurement], duration_s: float = 0.0
) -> TaskResult:
    """Turn per-frame measurements into a TaskResult (pure function).

    Applies the relative blink/blur gates, then requires at least
    MIN_VALID_FRACTION (and MIN_VALID_FRAMES) valid frames.
    """
    apply_relative_gates(frames)
    valid = [f for f in frames if f.valid]
    n, n_valid = len(frames), len(valid)
    rejected = dict(Counter(f.reason for f in frames if not f.valid))
    fraction = n_valid / n if n else 0.0
    result = TaskResult(
        name=name, ok=True, n_frames=n, n_valid=n_valid, valid_fraction=fraction,
        duration_s=float(duration_s), rejected=rejected,
        created=time.strftime("%Y-%m-%dT%H:%M:%S"),
    )
    if n == 0:
        result.ok, result.failure_reason = False, "no frames received from the camera"
    elif fraction < C.MIN_VALID_FRACTION or n_valid < C.MIN_VALID_FRAMES:
        worst = max(rejected.items(), key=lambda kv: kv[1]) if rejected else ("too_few_frames", n)
        result.ok = False
        result.failure_reason = (
            f"only {n_valid}/{n} frames valid ({100 * fraction:.0f}%, need "
            f"{100 * C.MIN_VALID_FRACTION:.0f}% and >= {C.MIN_VALID_FRAMES}); "
            f"main cause: {worst[0]} ({worst[1]} frames)"
        )
    if valid:
        for q in QUANTITIES:
            vals = np.array([f.value(q) for f in valid], dtype=float)
            vals = vals[np.isfinite(vals)]
            if vals.size == 0:
                continue
            q1, med, q3 = np.percentile(vals, [25, 50, 75])
            result.stats[q] = {"median": float(med), "q1": float(q1), "q3": float(q3), "iqr": float(q3 - q1)}
        for eye in EYES:
            result.lens_points[eye] = [
                [float(f.eyes[eye].lens_nasal_mm), float(f.eyes[eye].lens_drop_mm)]
                for f in valid
                if np.isfinite(f.eyes[eye].lens_nasal_mm) and np.isfinite(f.eyes[eye].lens_drop_mm)
            ]
    return result


def capture_task(
    name: str,
    seconds: float = C.CAPTURE_SECONDS,
    *,
    source,
    tracker,
    cam: CameraCalibration,
    person: PersonCalibration,
    on_frame: Optional[Callable] = None,
    clock: Callable[[], float] = time.monotonic,
) -> TaskResult:
    """Capture one task for ``seconds`` and summarise it.

    Frames are rejected for: face lost, |head yaw| > 20 deg, blink (eye
    aspect ratio), motion blur (Laplacian variance). At least 60 % of the
    frames must be valid, otherwise ``TaskResult.ok`` is False and
    ``failure_reason`` says why.

    Args:
        name: task label.
        seconds: capture length.
        source: anything with ``read() -> (ok, frame_bgr)`` (cv2.VideoCapture).
        tracker: anything with ``process(frame_bgr) -> FaceObservation``.
        cam, person: calibrations.
        on_frame: optional callback ``(frame_bgr, observation, measurement,
            elapsed_s)`` for live display; return False to abort early.
        clock: time source in seconds (injectable for tests).
    """
    frames: List[FrameMeasurement] = []
    start = clock()
    while True:
        elapsed = clock() - start
        if elapsed >= seconds:
            break
        ok, frame = source.read()
        if not ok or frame is None:
            frames.append(FrameMeasurement(valid=False, reason="no_frame"))
            continue
        obs = tracker.process(frame)
        m = measure_frame(obs, cam, person)
        frames.append(m)
        if on_frame is not None and on_frame(frame, obs, m, elapsed) is False:
            break
    return summarise_task(name, frames, clock() - start)


# --------------------------------------------------------------------------
# Session
# --------------------------------------------------------------------------

@dataclass
class Session:
    """One patient session: calibrations + captured tasks, serialisable to JSON.

    Attributes:
        camera: camera calibration used.
        person: person calibration (None until the zero-reference step).
        tasks: captured tasks in order.
        notes: free-form dict for later modules (e.g. near-point results).
        created: ISO timestamp.
        constants: snapshot of the physical assumptions used.
        schema_version: JSON schema version.
    """

    camera: CameraCalibration
    person: Optional[PersonCalibration] = None
    tasks: List[TaskResult] = field(default_factory=list)
    notes: dict = field(default_factory=dict)
    created: str = field(default_factory=lambda: time.strftime("%Y-%m-%dT%H:%M:%S"))
    constants: dict = field(default_factory=C.snapshot)
    schema_version: int = C.SCHEMA_VERSION

    def add_task(self, task: TaskResult) -> None:
        self.tasks.append(task)

    def to_dict(self) -> dict:
        return _clean({
            "schema_version": self.schema_version,
            "created": self.created,
            "constants": self.constants,
            "camera": self.camera.to_dict(),
            "person": self.person.to_dict() if self.person else None,
            "tasks": [t.to_dict() for t in self.tasks],
            "notes": self.notes,
        })

    @classmethod
    def from_dict(cls, d: dict) -> "Session":
        return cls(
            camera=CameraCalibration.from_dict(d["camera"]),
            person=PersonCalibration.from_dict(d["person"]) if d.get("person") else None,
            tasks=[TaskResult.from_dict(t) for t in d.get("tasks", [])],
            notes=d.get("notes", {}),
            created=d.get("created", ""),
            constants=d.get("constants", {}),
            schema_version=int(d.get("schema_version", C.SCHEMA_VERSION)),
        )

    def save(self, directory: Optional[str] = None) -> str:
        """Write ``<directory>/session_<YYYYmmdd_HHMMSS>.json``; returns the path."""
        directory = directory or default_data_dir()
        os.makedirs(directory, exist_ok=True)
        path = os.path.join(directory, f"session_{time.strftime('%Y%m%d_%H%M%S')}.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(self.to_dict(), fh, indent=2, allow_nan=False)
        return path

    @classmethod
    def load(cls, path: str) -> "Session":
        with open(path, "r", encoding="utf-8") as fh:
            return cls.from_dict(json.load(fh))


def _clean(obj):
    """Make an object strict-JSON safe: numpy -> python, nan/inf -> None."""
    if isinstance(obj, dict):
        return {str(k): _clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_clean(v) for v in obj]
    if isinstance(obj, np.ndarray):
        return _clean(obj.tolist())
    if isinstance(obj, (np.floating, float)):
        return float(obj) if np.isfinite(obj) else None
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    return obj
