"""Near-point / far-point focus tests and the tentative reading add.

Built only on the documented Module 1 API (HANDOFF.md): ``measure_frame`` for
the tracked working distance, ``Session.notes`` for storage.

NOT a prescription. Every add produced here carries the label
"tentative, for professional confirmation".

Procedure (one trial)
    Near point: a printed fine-text target is held beside the camera; the
    patient moves the camera closer until the text blurs and signals stop.
    Far point: the same, moving away until the text blurs.
    The distance at the stop signal is the median tracked distance over the
    last STOP_WINDOW_S seconds, so a single noisy frame cannot decide it.

Optics (dioptres D = 1000 / distance_mm = 100 / distance_cm)
    near_point_D = 1000 / near point distance
    far_point_D  = 1000 / far point distance, or 0 if the text stayed clear
                   out to FAR_LIMIT_MM (ASSUMPTION: far point treated as
                   distant; this test cannot see long sight)
    amplitude_D  = near_point_D - far_point_D          (focusing range)
    add_D        = demand_D - (far_point_D + amplitude_D / 2)
                   clipped to [0, +3.50], rounded to the nearest 0.25 D

Limits of the test itself
    Near point beyond NEAR_LIMIT_MM (~65 cm): reported as "beyond arm's
    length" instead of a number. The amplitude is then only known as an upper
    bound, so the add is a MINIMUM (``add_is_minimum``).
    Blur before FAR_LIMIT_MM (~70 cm) when moving away: flagged as likely
    short sight, with the far-point dioptres.

Stop signal
    ``KeyStopSignal`` (spacebar, always available) and ``VoskStopSignal``
    (offline keyword spotting, English "stop" / Hindi "ruko"). Voice is
    optional: with no vosk package, model or microphone the tests run on the
    spacebar alone. Vosk setup is described in ``VoskStopSignal``.
"""
from __future__ import annotations

import json
import math
import os
import queue
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable, Deque, Dict, Iterable, List, Optional, Sequence, Tuple

import numpy as np

from .camera import CameraCalibration
from .capture import PersonCalibration, Session, TaskResult, measure_frame

# --------------------------------------------------------------------------
# Constants (protocol limits from the project brief; engineering values marked)
# --------------------------------------------------------------------------

#: Label attached to every add (project brief).
TENTATIVE_LABEL: str = "tentative, for professional confirmation"

#: Near point further than this is "beyond arm's length" (brief: ~65 cm).
NEAR_LIMIT_MM: float = 650.0
#: Blur before this distance when moving away suggests short sight (brief: ~70 cm).
FAR_LIMIT_MM: float = 700.0

#: Add limits and step (project brief).
ADD_MIN_D: float = 0.0
ADD_MAX_D: float = 3.50
ADD_STEP_D: float = 0.25

#: Trials per test (project brief).
N_TRIALS: int = 3

#: Engineering: the stop distance is the median over this many seconds before
#: the signal. Also absorbs part of the reaction / speech-recognition delay.
STOP_WINDOW_S: float = 0.5
#: Engineering: a trial is abandoned after this long without a signal.
TRIAL_TIMEOUT_S: float = 45.0

#: Key under which results are stored in ``Session.notes``.
NOTES_KEY: str = "focus_tests"
FOCUS_SCHEMA_VERSION: int = 1

#: Words that mean "stop". Latin entries match English models; the Devanagari
#: entries are what a Hindi vosk model outputs for "ruko" and its close forms.
STOP_WORDS_EN: Tuple[str, ...] = ("stop",)
STOP_WORDS_HI: Tuple[str, ...] = ("रुको", "रुक", "रुकिए", "स्टॉप")   # last one: English "stop" as a Hindi model writes it
STOP_WORDS_ROMAN_HI: Tuple[str, ...] = ("ruko", "ruk", "rukiye")


def dioptres(distance_mm: Optional[float]) -> float:
    """1000 / distance_mm (nan for missing or non-positive distances)."""
    if distance_mm is None or not math.isfinite(distance_mm) or distance_mm <= 0:
        return float("nan")
    return 1000.0 / distance_mm


# --------------------------------------------------------------------------
# Add formula (pure)
# --------------------------------------------------------------------------

def round_to_step(value: float, step: float = ADD_STEP_D) -> float:
    """Round to the nearest multiple of ``step``; exact halves round up."""
    return math.floor(value / step + 0.5) * step


def amplitude_dioptres(near_point_D: float, far_point_D: float) -> float:
    """Focusing range = near-point dioptres - far-point dioptres.

    Returns nan if either input is missing or if the near point is not closer
    than the far point (inconsistent measurements).
    """
    if not (math.isfinite(near_point_D) and math.isfinite(far_point_D)):
        return float("nan")
    amplitude = near_point_D - far_point_D
    return amplitude if amplitude > 0 else float("nan")


def raw_add(demand_D: float, far_point_D: float, amplitude_D: float) -> float:
    """Unclipped, unrounded add: demand - (far point + amplitude / 2)."""
    if not all(math.isfinite(x) for x in (demand_D, far_point_D, amplitude_D)):
        return float("nan")
    return demand_D - (far_point_D + amplitude_D / 2.0)


def tentative_add(demand_D: float, far_point_D: float, amplitude_D: float) -> float:
    """Tentative reading add in dioptres.

        add = demand - (far_point_D + amplitude / 2)

    clipped to [0, +3.50] and rounded to the nearest 0.25 D. Half of the
    focusing range is kept in reserve. Returns nan if any input is missing.
    Tentative, for professional confirmation.
    """
    raw = raw_add(demand_D, far_point_D, amplitude_D)
    if not math.isfinite(raw):
        return float("nan")
    return round_to_step(min(max(raw, ADD_MIN_D), ADD_MAX_D))


# --------------------------------------------------------------------------
# Trials and per-test summaries
# --------------------------------------------------------------------------

@dataclass
class PointTrial:
    """One near- or far-point trial.

    Attributes:
        outcome: "stop"  - patient signalled blur at ``distance_mm``;
                 "limit" - no blur end point: near test = text never clear
                           within reach, far test = still clear at the limit;
                 "aborted" / "timeout" / "no_measurement" - trial not usable.
        distance_mm: tracked camera-to-eye distance at the signal (None if unknown).
        signal: what ended the trial ("key", "voice:stop", "auto", ...).
    """

    outcome: str
    distance_mm: Optional[float] = None
    signal: str = ""

    @property
    def usable(self) -> bool:
        return self.outcome in ("stop", "limit")

    def to_dict(self) -> dict:
        return {
            "outcome": self.outcome,
            "distance_cm": None if self.distance_mm is None else round(self.distance_mm / 10.0, 2),
            "signal": self.signal,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "PointTrial":
        cm = d.get("distance_cm")
        return cls(d["outcome"], None if cm is None else float(cm) * 10.0, d.get("signal", ""))


@dataclass
class PointResult:
    """Summary of one test (three trials).

    Attributes:
        kind: "near" or "far".
        status: near: "measured" | "beyond_arms_length" | "not_done"
                far:  "blur_before_limit" | "clear_to_limit" | "not_done"
        trials: the individual trials.
        median_cm / spread_cm: median and max-min range of the stop distances
            (nan when no number is reported).
        median_D / spread_D: the same in dioptres (computed per trial).
        point_D: the dioptre value used in the add formula (near: median_D,
            or the 65 cm bound when beyond arm's length; far: median_D, or 0
            when clear to the limit). nan if the test was not done.
        is_bound: True when ``point_D`` is only a bound, not a measurement.
        likely_short_sight: far test only.
        message: one human-readable line.
    """

    kind: str
    status: str = "not_done"
    trials: List[PointTrial] = field(default_factory=list)
    median_cm: float = float("nan")
    spread_cm: float = float("nan")
    median_D: float = float("nan")
    spread_D: float = float("nan")
    point_D: float = float("nan")
    is_bound: bool = False
    likely_short_sight: bool = False
    message: str = "not done"

    def to_dict(self) -> dict:
        return {
            "kind": self.kind,
            "status": self.status,
            "trials": [t.to_dict() for t in self.trials],
            "median_cm": _num(self.median_cm),
            "spread_cm": _num(self.spread_cm),
            "median_D": _num(self.median_D),
            "spread_D": _num(self.spread_D),
            "point_D": _num(self.point_D),
            "is_bound": self.is_bound,
            "likely_short_sight": self.likely_short_sight,
            "message": self.message,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "PointResult":
        return cls(
            kind=d["kind"], status=d.get("status", "not_done"),
            trials=[PointTrial.from_dict(t) for t in d.get("trials", [])],
            median_cm=_nan(d.get("median_cm")), spread_cm=_nan(d.get("spread_cm")),
            median_D=_nan(d.get("median_D")), spread_D=_nan(d.get("spread_D")),
            point_D=_nan(d.get("point_D")), is_bound=bool(d.get("is_bound", False)),
            likely_short_sight=bool(d.get("likely_short_sight", False)),
            message=d.get("message", ""),
        )


def _classify(trials: Sequence[PointTrial], kind: str) -> Tuple[List[float], int, int]:
    """Split usable trials into numeric stop distances and "limit" trials.

    A stop beyond the test's limit counts as a limit trial: for the near test
    a stop further than NEAR_LIMIT_MM, for the far test a stop at or beyond
    FAR_LIMIT_MM.
    """
    stops: List[float] = []
    limits = 0
    for t in trials:
        if not t.usable:
            continue
        d = t.distance_mm
        beyond = d is not None and (d > NEAR_LIMIT_MM if kind == "near" else d >= FAR_LIMIT_MM)
        if t.outcome == "limit" or d is None or beyond:
            limits += 1
        else:
            stops.append(float(d))
    return stops, limits, len(stops) + limits


def _fill_stats(result: PointResult, stops_mm: Sequence[float]) -> None:
    d = np.asarray(stops_mm, dtype=float)
    dio = 1000.0 / d
    result.median_cm = float(np.median(d)) / 10.0
    result.spread_cm = float(d.max() - d.min()) / 10.0
    result.median_D = float(np.median(dio))
    result.spread_D = float(dio.max() - dio.min())


def summarise_near_point(trials: Sequence[PointTrial]) -> PointResult:
    """Median and spread of the near point over the trials.

    If at least half of the usable trials ended beyond NEAR_LIMIT_MM (or with
    "text never clear"), the result is "beyond arm's length": no number is
    reported and ``point_D`` is the bound 1000 / NEAR_LIMIT_MM.
    """
    result = PointResult(kind="near", trials=list(trials))
    stops, limits, usable = _classify(trials, "near")
    if usable == 0:
        return result
    if limits * 2 >= usable:
        result.status = "beyond_arms_length"
        result.point_D = dioptres(NEAR_LIMIT_MM)
        result.is_bound = True
        result.message = f"Near point: beyond arm's length (further than {NEAR_LIMIT_MM / 10:.0f} cm)"
        return result
    _fill_stats(result, stops)
    result.status = "measured"
    result.point_D = result.median_D
    result.message = (f"Near point: {result.median_cm:.1f} cm (spread {result.spread_cm:.1f} cm) = "
                      f"{result.median_D:.2f} D (spread {result.spread_D:.2f} D), {len(stops)} trials")
    return result


def summarise_far_point(trials: Sequence[PointTrial]) -> PointResult:
    """Median and spread of the far point over the trials.

    Blur before FAR_LIMIT_MM in the majority of trials flags likely short
    sight with the far-point dioptres. Otherwise the text stayed clear to the
    limit and ``point_D`` is 0 (far point treated as distant - an assumption;
    this test cannot detect long sight).
    """
    result = PointResult(kind="far", trials=list(trials))
    stops, limits, usable = _classify(trials, "far")
    if usable == 0:
        return result
    if limits * 2 >= usable:
        result.status = "clear_to_limit"
        result.point_D = 0.0
        result.is_bound = True
        result.message = f"Far point: text stayed clear out to {FAR_LIMIT_MM / 10:.0f} cm (no sign of short sight here)"
        return result
    _fill_stats(result, stops)
    result.status = "blur_before_limit"
    result.point_D = result.median_D
    result.likely_short_sight = True
    result.message = (f"Far point: blur at {result.median_cm:.1f} cm (spread {result.spread_cm:.1f} cm) = "
                      f"{result.median_D:.2f} D far point - likely short sight")
    return result


# --------------------------------------------------------------------------
# Per-task add and the full profile
# --------------------------------------------------------------------------

@dataclass
class TaskAdd:
    """Tentative add for one captured task.

    Attributes:
        task: task name.
        demand_D: the task's median focusing demand.
        add_D: clipped, rounded add (nan if it could not be computed).
        raw_add_D: the unclipped, unrounded value.
        add_is_minimum: True when the near point was beyond arm's length, so
            the true add may be higher.
        note: explanation for special cases ("" otherwise).
        label: always TENTATIVE_LABEL.
    """

    task: str
    demand_D: float
    add_D: float = float("nan")
    raw_add_D: float = float("nan")
    add_is_minimum: bool = False
    note: str = ""
    label: str = TENTATIVE_LABEL

    def to_dict(self) -> dict:
        return {
            "task": self.task, "demand_D": _num(self.demand_D), "add_D": _num(self.add_D),
            "raw_add_D": _num(self.raw_add_D), "add_is_minimum": self.add_is_minimum,
            "note": self.note, "label": self.label,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "TaskAdd":
        return cls(d["task"], _nan(d.get("demand_D")), _nan(d.get("add_D")), _nan(d.get("raw_add_D")),
                   bool(d.get("add_is_minimum", False)), d.get("note", ""), d.get("label", TENTATIVE_LABEL))

    def describe(self) -> str:
        if not math.isfinite(self.add_D):
            return f"{self.task}: add not available - {self.note}"
        text = f"{self.task}: demand {self.demand_D:.2f} D -> add {'at least ' if self.add_is_minimum else ''}+{self.add_D:.2f} D"
        return f"{text} ({self.label})" + (f"; {self.note}" if self.note else "")


def task_add(task_name: str, demand_D: float, near: PointResult, far: PointResult) -> TaskAdd:
    """Tentative add for one task from the two test summaries."""
    out = TaskAdd(task=task_name, demand_D=demand_D)
    if not math.isfinite(demand_D):
        out.note = "task has no valid focusing demand"
        return out
    if not math.isfinite(near.point_D) or not math.isfinite(far.point_D):
        out.note = "near-point and far-point tests are both needed"
        return out
    amplitude = amplitude_dioptres(near.point_D, far.point_D)
    if not math.isfinite(amplitude):
        out.note = "near point is not closer than far point - repeat the tests"
        return out
    out.raw_add_D = raw_add(demand_D, far.point_D, amplitude)
    out.add_D = tentative_add(demand_D, far.point_D, amplitude)
    out.add_is_minimum = near.is_bound
    notes = []
    if near.is_bound:
        notes.append("near point beyond arm's length, so this is a minimum")
    if out.raw_add_D > ADD_MAX_D:
        notes.append(f"limited to +{ADD_MAX_D:.2f} D")
    if far.likely_short_sight and demand_D < far.point_D:
        notes.append("task is further than the far point: distance blur, not a near-add problem")
    out.note = "; ".join(notes)
    return out


@dataclass
class FocusProfile:
    """Both tests plus the per-task adds; stored in ``Session.notes``."""

    near: PointResult = field(default_factory=lambda: PointResult(kind="near"))
    far: PointResult = field(default_factory=lambda: PointResult(kind="far"))
    amplitude_D: float = float("nan")
    amplitude_is_upper_bound: bool = False
    task_adds: List[TaskAdd] = field(default_factory=list)
    created: str = ""

    def to_dict(self) -> dict:
        return {
            "schema_version": FOCUS_SCHEMA_VERSION,
            "label": TENTATIVE_LABEL,
            "created": self.created,
            "limits": {"near_limit_cm": NEAR_LIMIT_MM / 10.0, "far_limit_cm": FAR_LIMIT_MM / 10.0,
                       "add_max_D": ADD_MAX_D, "add_step_D": ADD_STEP_D},
            "near_point": self.near.to_dict(),
            "far_point": self.far.to_dict(),
            "amplitude_D": _num(self.amplitude_D),
            "amplitude_is_upper_bound": self.amplitude_is_upper_bound,
            "task_adds": [a.to_dict() for a in self.task_adds],
        }

    @classmethod
    def from_dict(cls, d: dict) -> "FocusProfile":
        return cls(
            near=PointResult.from_dict(d["near_point"]),
            far=PointResult.from_dict(d["far_point"]),
            amplitude_D=_nan(d.get("amplitude_D")),
            amplitude_is_upper_bound=bool(d.get("amplitude_is_upper_bound", False)),
            task_adds=[TaskAdd.from_dict(a) for a in d.get("task_adds", [])],
            created=d.get("created", ""),
        )

    def summary_lines(self) -> List[str]:
        lines = [self.near.message, self.far.message]
        if math.isfinite(self.amplitude_D):
            lines.append(f"Focusing range (amplitude): {'at most ' if self.amplitude_is_upper_bound else ''}"
                         f"{self.amplitude_D:.2f} D")
        lines += [a.describe() for a in self.task_adds] or ["No captured tasks in this session, so no add was computed"]
        return lines


def build_focus_profile(
    near_trials: Sequence[PointTrial],
    far_trials: Sequence[PointTrial],
    tasks: Iterable[TaskResult] = (),
) -> FocusProfile:
    """Summarise both tests and compute the tentative add for every OK task."""
    near, far = summarise_near_point(near_trials), summarise_far_point(far_trials)
    return FocusProfile(
        near=near,
        far=far,
        amplitude_D=amplitude_dioptres(near.point_D, far.point_D),
        amplitude_is_upper_bound=near.is_bound,
        task_adds=[task_add(t.name, t.median("demand_D"), near, far) for t in tasks if t.ok],
        created=time.strftime("%Y-%m-%dT%H:%M:%S"),
    )


def write_to_session(session: Session, profile: FocusProfile) -> None:
    """Store the profile under ``session.notes["focus_tests"]``."""
    session.notes[NOTES_KEY] = profile.to_dict()


def read_from_session(session: Session) -> Optional[FocusProfile]:
    """Load the profile from a session, or None if the tests were not run."""
    data = session.notes.get(NOTES_KEY)
    return FocusProfile.from_dict(data) if data else None


# --------------------------------------------------------------------------
# Stop signals
# --------------------------------------------------------------------------

def find_stop_word(text: str) -> Optional[str]:
    """Return the stop word contained in recognised ``text`` (as whole word), else None."""
    words = text.lower().split()
    for w in STOP_WORDS_EN + STOP_WORDS_ROMAN_HI + STOP_WORDS_HI:
        if w in words:
            return w
    return None


class KeyStopSignal:
    """Spacebar fallback. The UI calls ``trigger()`` when the key is pressed."""

    description = "SPACE"

    def __init__(self) -> None:
        self._hit: Optional[str] = None

    def trigger(self, name: str = "key") -> None:
        self._hit = name

    def arm(self) -> None:
        """Forget anything signalled before the trial started."""
        self._hit = None

    def poll(self) -> Optional[str]:
        """Return the signal name once, then None until the next signal."""
        hit, self._hit = self._hit, None
        return hit

    def close(self) -> None:
        pass


class VoskStopSignal:
    """Offline keyword spotting for "stop" (English) and "ruko" (Hindi).

    Setup (once, while online; afterwards fully offline):
        .venv\\Scripts\\python.exe -m pip install vosk
        Unzip one or both small models from https://alphacephei.com/vosk/models into
            models/vosk-en/   (vosk-model-small-en-us-0.15: hears "stop")
            models/vosk-hi/   (vosk-model-small-hi-0.22:    hears "ruko")
        so that e.g. models/vosk-en/am/ and models/vosk-en/conf/ exist.

    Each model gets its own FULL-VOCABULARY recogniser, all fed from one
    microphone stream on a background thread; a stop is a stop word appearing
    in the running (partial) transcript. A recogniser restricted to just the
    stop words was tried and rejected: it forces similar speech onto "stop"
    ("step a bit closer" triggered it), the full vocabulary did not.
    Use ``VoskStopSignal.create()``; it returns None (with a reason) when the
    package, a model or the microphone is missing, so callers can fall back
    to the spacebar.

    vosk API used (verified on vosk 0.3.45): Model(path), KaldiRecognizer(model, rate),
    AcceptWaveform(bytes), PartialResult(), Result(), Reset().
    """

    SAMPLE_RATE = 16000
    MODEL_DIRS = {"en": ("vosk-en", STOP_WORDS_EN), "hi": ("vosk-hi", STOP_WORDS_HI)}

    def __init__(self, recognisers: Dict[str, object], stream, audio: "queue.Queue[bytes]") -> None:
        self._recognisers = recognisers
        self._stream = stream
        self._audio = audio
        self._hits: "queue.Queue[str]" = queue.Queue()
        self._armed = False
        self._running = True
        self.description = "voice (" + ", ".join(
            {"en": '"stop"', "hi": '"ruko"'}[k] for k in recognisers) + ") or SPACE"
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    @classmethod
    def create(cls, models_dir: Optional[str] = None) -> Tuple[Optional["VoskStopSignal"], str]:
        """Try to start voice spotting. Returns (signal or None, status text)."""
        models_dir = models_dir or os.path.join(
            os.path.abspath(os.path.join(os.path.dirname(__file__), "..")), "models")
        found = {lang: os.path.join(models_dir, sub) for lang, (sub, _) in cls.MODEL_DIRS.items()
                 if os.path.isdir(os.path.join(models_dir, sub))}
        if not found:
            return None, "no vosk model in models/vosk-en or models/vosk-hi"
        try:
            import vosk
            import sounddevice as sd
        except Exception as exc:  # package missing or audio backend broken
            return None, f"voice unavailable ({exc})"
        try:
            vosk.SetLogLevel(-1)
            recognisers = {}
            for lang, path in found.items():
                recognisers[lang] = vosk.KaldiRecognizer(vosk.Model(path), cls.SAMPLE_RATE)
            audio: "queue.Queue[bytes]" = queue.Queue()
            stream = sd.RawInputStream(
                samplerate=cls.SAMPLE_RATE, blocksize=4000, dtype="int16", channels=1,
                callback=lambda data, frames, t, status: audio.put(bytes(data)),
            )
            stream.start()
        except Exception as exc:  # bad model folder, no microphone, ...
            return None, f"voice unavailable ({exc})"
        signal = cls(recognisers, stream, audio)
        return signal, f"voice ready: {signal.description}"

    def _loop(self) -> None:
        while self._running:
            try:
                chunk = self._audio.get(timeout=0.2)
            except queue.Empty:
                continue
            for lang, rec in self._recognisers.items():
                if rec.AcceptWaveform(chunk):
                    text = json.loads(rec.Result()).get("text", "")
                else:
                    text = json.loads(rec.PartialResult()).get("partial", "")
                word = find_stop_word(text)
                if word and self._armed:
                    self._armed = False
                    self._hits.put(f"voice:{word}")
                if word:
                    rec.Reset()

    def arm(self) -> None:
        """Start listening for a new trial; drops anything heard before."""
        while not self._hits.empty():
            self._hits.get_nowait()
        for rec in self._recognisers.values():
            rec.Reset()
        self._armed = True

    def poll(self) -> Optional[str]:
        try:
            return self._hits.get_nowait()
        except queue.Empty:
            return None

    def close(self) -> None:
        self._running = False
        try:
            self._stream.stop()
            self._stream.close()
        except Exception:
            pass


class CombinedStopSignal:
    """Any of several stop signals (voice + spacebar)."""

    def __init__(self, *signals) -> None:
        self.signals = [s for s in signals if s is not None]
        self.description = next((s.description for s in self.signals if isinstance(s, VoskStopSignal)), "SPACE")

    def arm(self) -> None:
        for s in self.signals:
            s.arm()

    def poll(self) -> Optional[str]:
        for s in self.signals:
            hit = s.poll()
            if hit:
                return hit
        return None

    def close(self) -> None:
        for s in self.signals:
            s.close()


# --------------------------------------------------------------------------
# Running one trial (camera-agnostic, like capture_task)
# --------------------------------------------------------------------------

def run_point_trial(
    kind: str,
    *,
    source,
    tracker,
    cam: CameraCalibration,
    person: PersonCalibration,
    stop,
    on_frame: Optional[Callable] = None,
    clock: Callable[[], float] = time.monotonic,
    timeout_s: float = TRIAL_TIMEOUT_S,
) -> PointTrial:
    """Run one near- or far-point trial until the stop signal.

    Args:
        kind: "near" (camera moving closer) or "far" (moving away).
        source: anything with ``read() -> (ok, frame_bgr)``.
        tracker: anything with ``process(frame_bgr) -> FaceObservation``.
        cam, person: Module 1 calibrations.
        stop: object with ``arm()`` and ``poll() -> Optional[str]``.
        on_frame: optional ``(frame, observation, measurement, distance_mm,
            elapsed_s) -> Optional[str]`` for display and keys. It may return
            "limit" (no blur end point: near = never clear, far = still clear)
            or "abort"; anything else continues. ``distance_mm`` is the
            current windowed distance (nan if unknown).
        clock: time source in seconds (injectable for tests).
        timeout_s: give up after this long.

    Returns:
        PointTrial. In the far test the trial ends by itself with outcome
        "limit" once the windowed distance reaches FAR_LIMIT_MM.
    """
    if kind not in ("near", "far"):
        raise ValueError("kind must be 'near' or 'far'")
    window: Deque[Tuple[float, float, bool]] = deque()   # (time, distance_mm, valid)
    stop.arm()
    start = clock()

    def windowed(now: float) -> float:
        while window and now - window[0][0] > STOP_WINDOW_S:
            window.popleft()
        good = [d for _, d, valid in window if valid] or [d for _, d, _ in window]
        return float(np.median(good)) if good else float("nan")

    while True:
        now = clock()
        if now - start > timeout_s:
            return PointTrial("timeout")
        ok, frame = source.read()
        if not ok or frame is None:
            continue
        obs = tracker.process(frame)
        m = measure_frame(obs, cam, person)
        if math.isfinite(m.distance_mm):
            window.append((now, m.distance_mm, m.valid))
        distance = windowed(now)

        action = on_frame(frame, obs, m, distance, now - start) if on_frame else None
        if action == "abort":
            return PointTrial("aborted")
        if action == "limit":
            return PointTrial("limit", distance if math.isfinite(distance) else None, "key")
        signal = stop.poll()
        if signal:
            if not math.isfinite(distance):
                return PointTrial("no_measurement", None, signal)
            return PointTrial("stop", distance, signal)
        if kind == "far" and math.isfinite(distance) and distance >= FAR_LIMIT_MM:
            return PointTrial("limit", distance, "auto")


def _num(x: float):
    """nan/inf -> None for strict JSON; round to 3 decimals."""
    return round(float(x), 3) if x is not None and math.isfinite(x) else None


def _nan(x) -> float:
    return float("nan") if x is None else float(x)
