"""Near/far-point summaries, the tentative add formula and trial running (no camera, no microphone)."""
from __future__ import annotations

import json
import math

import numpy as np
import pytest

from core import focus_tests as F
from core.capture import Session, TaskResult, calibrate_person
from core.focus_tests import (
    FocusProfile, KeyStopSignal, PointTrial, amplitude_dioptres, build_focus_profile, find_stop_word,
    raw_add, read_from_session, round_to_step, run_point_trial, summarise_far_point,
    summarise_near_point, task_add, tentative_add, write_to_session,
)
from tests.synthetic import SyntheticHead, make_camera


def stops(*cm):
    return [PointTrial("stop", c * 10.0, "key") for c in cm]


def task(name, demand_D, ok=True):
    stats = {"demand_D": {"median": demand_D, "q1": demand_D, "q3": demand_D, "iqr": 0.0}}
    return TaskResult(name=name, ok=ok, stats=stats if ok else {})


# ---------------------------------------------------------------- add formula

def test_add_formula_worked_example():
    # Task at 40 cm (2.50 D), far point distant (0 D), near point 50 cm (2.00 D amplitude):
    # add = 2.50 - (0 + 2.00 / 2) = 1.50
    assert tentative_add(2.50, 0.0, 2.00) == pytest.approx(1.50)
    assert raw_add(2.50, 0.0, 2.00) == pytest.approx(1.50)


def test_add_includes_far_point():
    # Far point 50 cm (2.00 D), near point 20 cm (5.00 D) -> amplitude 3.00 D.
    # Task at 25 cm (4.00 D): add = 4.00 - (2.00 + 1.50) = 0.50
    assert tentative_add(4.00, 2.00, amplitude_dioptres(5.00, 2.00)) == pytest.approx(0.50)


def test_add_clipped_at_zero():
    # Young eye: amplitude 8 D, task 2.5 D -> raw -1.5 -> 0
    assert raw_add(2.5, 0.0, 8.0) == pytest.approx(-1.5)
    assert tentative_add(2.5, 0.0, 8.0) == 0.0
    # Task further than the far point -> negative -> 0
    assert tentative_add(1.0, 2.0, 1.0) == 0.0


def test_add_clipped_at_plus_3_50():
    assert tentative_add(6.0, 0.0, 0.5) == pytest.approx(3.50)   # raw 5.75
    assert tentative_add(3.51, 0.0, 0.0001) == pytest.approx(3.50)
    assert tentative_add(3.50, 0.0, 0.0) == pytest.approx(3.50)


@pytest.mark.parametrize("raw, expected", [
    (0.0, 0.0), (0.12, 0.0), (0.125, 0.25), (0.13, 0.25), (0.37, 0.25), (0.375, 0.5),
    (1.10, 1.0), (1.13, 1.25), (2.62, 2.5), (2.63, 2.75), (3.38, 3.5),
])
def test_add_rounded_to_quarter_dioptre(raw, expected):
    assert tentative_add(raw, 0.0, 0.0) == pytest.approx(expected)
    assert (tentative_add(raw, 0.0, 0.0) / 0.25) == pytest.approx(round(tentative_add(raw, 0.0, 0.0) / 0.25))


def test_round_to_step_halves_round_up():
    assert round_to_step(0.125) == pytest.approx(0.25)
    assert round_to_step(0.375) == pytest.approx(0.5)     # not banker's rounding
    assert round_to_step(0.624) == pytest.approx(0.5)


def test_add_missing_inputs_give_nan():
    nan = float("nan")
    assert math.isnan(tentative_add(nan, 0.0, 2.0))
    assert math.isnan(tentative_add(2.5, nan, 2.0))
    assert math.isnan(tentative_add(2.5, 0.0, nan))


def test_amplitude():
    assert amplitude_dioptres(4.0, 1.0) == pytest.approx(3.0)
    assert math.isnan(amplitude_dioptres(1.0, 2.0))       # near point further than far point
    assert math.isnan(amplitude_dioptres(2.0, 2.0))
    assert math.isnan(amplitude_dioptres(float("nan"), 0.0))


def test_dioptres_helper():
    assert F.dioptres(400.0) == pytest.approx(2.5)
    assert math.isnan(F.dioptres(None)) and math.isnan(F.dioptres(0.0))


# ---------------------------------------------------------------- summaries

def test_near_point_median_and_spread():
    r = summarise_near_point(stops(24.0, 25.0, 28.0))
    assert r.status == "measured" and not r.is_bound
    assert r.median_cm == pytest.approx(25.0) and r.spread_cm == pytest.approx(4.0)
    assert r.median_D == pytest.approx(4.0)
    assert r.spread_D == pytest.approx(100 / 24.0 - 100 / 28.0)
    assert r.point_D == pytest.approx(4.0)
    assert "25.0 cm" in r.message and "4.00 D" in r.message


def test_near_point_beyond_arms_length():
    r = summarise_near_point(stops(68.0, 70.0, 60.0))
    assert r.status == "beyond_arms_length" and r.is_bound
    assert math.isnan(r.median_cm) and "beyond arm's length" in r.message
    assert r.point_D == pytest.approx(1000.0 / F.NEAR_LIMIT_MM)
    # Explicit "never clear" trials count the same way.
    r = summarise_near_point([PointTrial("limit", None, "key")] * 2 + stops(50.0))
    assert r.status == "beyond_arms_length"
    # One outlier does not flip a measured result.
    assert summarise_near_point(stops(30.0, 32.0, 70.0)).status == "measured"
    assert summarise_near_point(stops(30.0, 32.0, 70.0)).median_cm == pytest.approx(31.0)


def test_far_point_blur_flags_short_sight():
    r = summarise_far_point(stops(48.0, 50.0, 55.0))
    assert r.status == "blur_before_limit" and r.likely_short_sight
    assert r.median_cm == pytest.approx(50.0) and r.point_D == pytest.approx(2.0)
    assert "short sight" in r.message


def test_far_point_clear_to_limit():
    trials = [PointTrial("limit", 702.0, "auto")] * 2 + stops(66.0)
    r = summarise_far_point(trials)
    assert r.status == "clear_to_limit" and not r.likely_short_sight
    assert r.point_D == 0.0 and r.is_bound
    assert summarise_far_point(stops(70.0, 72.0, 75.0)).status == "clear_to_limit"   # stops at/after 70 cm


def test_unusable_trials_are_ignored():
    trials = [PointTrial("aborted"), PointTrial("timeout"), PointTrial("no_measurement", None, "key")]
    assert summarise_near_point(trials).status == "not_done"
    assert summarise_far_point([]).status == "not_done"
    assert summarise_near_point(trials + stops(30.0)).median_cm == pytest.approx(30.0)


# ---------------------------------------------------------------- per-task adds

def test_task_add_normal_case():
    near, far = summarise_near_point(stops(50, 50, 50)), summarise_far_point([PointTrial("limit", 700.0, "auto")] * 3)
    a = task_add("sewing", 2.5, near, far)
    assert a.add_D == pytest.approx(1.5) and not a.add_is_minimum and a.note == ""
    assert a.label == "tentative, for professional confirmation"
    assert "tentative, for professional confirmation" in a.describe()


def test_task_add_is_minimum_when_near_point_beyond_reach():
    near, far = summarise_near_point(stops(70, 72, 71)), summarise_far_point([PointTrial("limit", 700.0, "auto")] * 3)
    a = task_add("reading", 2.5, near, far)
    amplitude_bound = 1000.0 / 650.0
    assert a.raw_add_D == pytest.approx(2.5 - amplitude_bound / 2)
    assert a.add_D == pytest.approx(1.75) and a.add_is_minimum
    assert "at least" in a.describe() and "minimum" in a.note


def test_task_add_short_sight_and_far_task():
    near, far = summarise_near_point(stops(10, 10, 10)), summarise_far_point(stops(40, 40, 40))   # 10 D, 2.5 D
    a = task_add("counter", 1.5, near, far)          # task at 67 cm, beyond the 40 cm far point
    assert a.add_D == 0.0 and "further than the far point" in a.note
    b = task_add("sewing", 7.0, near, far)           # 7 - (2.5 + 3.75) = 0.75
    assert b.add_D == pytest.approx(0.75)


def test_task_add_inconsistent_or_missing_tests():
    near, far = summarise_near_point(stops(50, 50, 50)), summarise_far_point(stops(40, 40, 40))
    a = task_add("x", 2.5, near, far)
    assert math.isnan(a.add_D) and "repeat" in a.note
    b = task_add("x", 2.5, near, summarise_far_point([]))
    assert math.isnan(b.add_D) and "both needed" in b.note
    c = task_add("x", float("nan"), near, far)
    assert math.isnan(c.add_D)


def test_profile_and_session_round_trip(tmp_path):
    cam = make_camera()
    session = Session(camera=cam, tasks=[task("sewing", 3.0), task("reading", 2.5), task("failed", 0.0, ok=False)])
    profile = build_focus_profile(stops(38, 40, 44), [PointTrial("limit", 700.0, "auto")] * 3, session.tasks)
    assert profile.amplitude_D == pytest.approx(2.5)
    assert [a.task for a in profile.task_adds] == ["sewing", "reading"]        # failed task skipped
    assert [a.add_D for a in profile.task_adds] == pytest.approx([1.75, 1.25])

    write_to_session(session, profile)
    path = session.save(str(tmp_path))
    with open(path, encoding="utf-8") as fh:
        raw = json.load(fh)
    block = raw["notes"]["focus_tests"]
    assert block["label"] == "tentative, for professional confirmation"
    assert block["near_point"]["median_cm"] == pytest.approx(40.0)
    assert block["far_point"]["median_cm"] is None                              # strict JSON, no NaN
    assert block["task_adds"][0] == {
        "task": "sewing", "demand_D": 3.0, "add_D": 1.75, "raw_add_D": 1.75,
        "add_is_minimum": False, "note": "", "label": "tentative, for professional confirmation",
    }

    loaded = read_from_session(Session.load(path))
    assert isinstance(loaded, FocusProfile)
    assert loaded.to_dict() == profile.to_dict()
    assert read_from_session(Session(camera=cam)) is None
    assert any("sewing" in line for line in profile.summary_lines())


# ---------------------------------------------------------------- stop signals

def test_find_stop_word():
    assert find_stop_word("stop") == "stop"
    assert find_stop_word("please STOP now") == "stop"
    assert find_stop_word("ruko") == "ruko"
    assert find_stop_word("रुको") == "रुको"
    assert find_stop_word("यश स्टॉप") == "स्टॉप"          # English "stop" as heard by a Hindi model
    assert find_stop_word("[unk]") is None and find_stop_word("") is None
    assert find_stop_word("unstoppable") is None       # whole words only


def test_key_stop_signal():
    s = KeyStopSignal()
    assert s.poll() is None
    s.trigger()
    s.arm()                      # a press before the trial starts is discarded
    assert s.poll() is None
    s.trigger()
    assert s.poll() == "key" and s.poll() is None


# ---------------------------------------------------------------- trial runner

class MovingScene:
    """Fake camera + tracker: the head moves along the optical axis over time."""

    def __init__(self, cam, head, clock, start_mm, speed_mm_s):
        self.cam, self.head, self.clock = cam, head, clock
        self.start_mm, self.speed = start_mm, speed_mm_s

    def read(self):
        return True, np.zeros((2, 2, 3), np.uint8)

    def process(self, frame):
        z = self.start_mm + self.speed * self.clock.t
        return self.head.render(np.eye(3), np.array([0.0, 0.0, z]), self.cam)[0]


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        self.t += 1 / 30
        return self.t


@pytest.fixture
def rig():
    cam, head = make_camera(), SyntheticHead()
    return cam, head, calibrate_person(head.zero_reference_frames(cam), cam)


def test_near_trial_records_distance_at_stop(rig):
    cam, head, person = rig
    clock, stop = Clock(), KeyStopSignal()
    scene = MovingScene(cam, head, clock, start_mm=450.0, speed_mm_s=-40.0)      # approaching slowly

    def on_frame(frame, obs, m, distance, elapsed):
        if clock.t >= 4.0:
            stop.trigger()

    trial = run_point_trial("near", source=scene, tracker=scene, cam=cam, person=person,
                            stop=stop, on_frame=on_frame, clock=clock)
    assert trial.outcome == "stop" and trial.signal == "key"
    # Head at ~290 mm when signalled; the 0.5 s window median lags by ~10 mm.
    assert trial.distance_mm == pytest.approx(290.0, abs=15.0)


def test_far_trial_ends_itself_at_limit(rig):
    cam, head, person = rig
    clock = Clock()
    scene = MovingScene(cam, head, clock, start_mm=400.0, speed_mm_s=60.0)
    trial = run_point_trial("far", source=scene, tracker=scene, cam=cam, person=person,
                            stop=KeyStopSignal(), clock=clock)
    assert trial.outcome == "limit" and trial.signal == "auto"
    assert trial.distance_mm >= F.FAR_LIMIT_MM
    assert summarise_far_point([trial]).status == "clear_to_limit"


def test_trial_abort_limit_key_and_timeout(rig):
    cam, head, person = rig
    for action, outcome in (("abort", "aborted"), ("limit", "limit")):
        clock = Clock()
        scene = MovingScene(cam, head, clock, 400.0, 0.0)
        trial = run_point_trial("near", source=scene, tracker=scene, cam=cam, person=person,
                                stop=KeyStopSignal(), on_frame=lambda *a, act=action: act, clock=clock)
        assert trial.outcome == outcome
    clock = Clock()
    scene = MovingScene(cam, head, clock, 400.0, 0.0)
    trial = run_point_trial("near", source=scene, tracker=scene, cam=cam, person=person,
                            stop=KeyStopSignal(), clock=clock, timeout_s=2.0)
    assert trial.outcome == "timeout" and not trial.usable
    with pytest.raises(ValueError):
        run_point_trial("middle", source=scene, tracker=scene, cam=cam, person=person, stop=KeyStopSignal())
