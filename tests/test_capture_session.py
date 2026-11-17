"""Capture logic, camera calibration storage and Session JSON (no camera)."""
from __future__ import annotations

import json

import numpy as np
import pytest

from core import constants as C
from core.camera import (
    ResolutionMismatchError, focal_from_a4, load_calibration, make_calibration,
    quad_side_lengths, require_matching_resolution, save_calibration,
)
from core.capture import (
    QUANTITIES, Session, calibrate_person, capture_task, measure_frame, summarise_task,
)
from core.landmarks import FaceObservation
from tests.synthetic import SyntheticHead, make_camera, rot_x


@pytest.fixture
def world():
    cam = make_camera()
    head = SyntheticHead()
    person = calibrate_person(head.zero_reference_frames(cam), cam)
    return cam, head, person


def frames_for(world, n, tilt=20.0):
    cam, head, person = world
    R, pos = rot_x(-tilt), np.array([0.0, 0.0, 380.0])
    return [measure_frame(head.render(R, pos, cam, i * 33)[0], cam, person) for i in range(n)]


class FakeSource:
    """Stands in for cv2.VideoCapture; yields dummy frames."""

    def read(self):
        return True, np.zeros((4, 4, 3), np.uint8)


class FakeTracker:
    """Stands in for FaceTracker; replays prepared observations."""

    def __init__(self, observations):
        self.observations = list(observations)
        self.i = 0

    def process(self, frame):
        obs = self.observations[self.i % len(self.observations)]
        self.i += 1
        return obs


class FakeClock:
    """33 ms per call."""

    def __init__(self):
        self.t = 0.0

    def __call__(self):
        self.t += 0.033
        return self.t


# ---------------------------------------------------------------- camera

def test_focal_from_a4():
    assert focal_from_a4(594.0, 500.0) == pytest.approx(1000.0)
    with pytest.raises(ValueError):
        focal_from_a4(0.0, 500.0)


def test_quad_side_lengths_any_corner_order():
    quad = np.array([[0, 0], [210, 297], [210, 0], [0, 297]], dtype=float)
    assert quad_side_lengths(quad) == pytest.approx((297.0, 210.0))


def test_calibration_store_keyed_by_camera_and_resolution(tmp_path):
    path = str(tmp_path / "cal.json")
    a = make_calibration(0, 1280, 720, 950.0, method="a4_auto", a4_px=600, a4_distance_mm=470)
    b = make_calibration(1, 1920, 1080, 1400.0)
    save_calibration(a, path)
    save_calibration(b, path)
    assert load_calibration(0, 1280, 720, path).f_px == pytest.approx(950.0)
    assert load_calibration(1, 1920, 1080, path).f_px == pytest.approx(1400.0)
    assert load_calibration(0, 640, 480, path) is None
    assert a.cx == pytest.approx(639.5) and a.cy == pytest.approx(359.5)


def test_refuses_changed_resolution(world):
    cam, head, person = world
    require_matching_resolution(cam, 1280, 720)
    with pytest.raises(ResolutionMismatchError):
        require_matching_resolution(cam, 640, 480)
    obs, _ = head.render(np.eye(3), np.array([0.0, 0.0, 400.0]), cam)
    obs.image_size = (640, 480)
    with pytest.raises(ResolutionMismatchError):
        measure_frame(obs, cam, person)


# ---------------------------------------------------------------- capture

def test_summarise_ok(world):
    result = summarise_task("sewing", frames_for(world, 100), duration_s=5.0)
    assert result.ok and result.failure_reason == ""
    assert result.n_frames == 100 and result.valid_fraction == 1.0
    assert set(result.stats) == set(QUANTITIES)
    for q in QUANTITIES:
        s = result.stats[q]
        assert s["q1"] <= s["median"] <= s["q3"] and s["iqr"] == pytest.approx(s["q3"] - s["q1"])
    assert result.median("vertical_deg") == pytest.approx(20.0, abs=0.5)
    assert result.median("demand_D") == pytest.approx(1000.0 / result.median("distance_mm"))
    assert len(result.lens_points["R"]) == len(result.lens_points["L"]) == 100
    nasal, drop = result.lens_points["R"][0]
    assert drop == pytest.approx(C.LENS_DISTANCE_MM * np.tan(np.radians(20)), abs=0.3)


def test_summarise_fails_below_60_percent(world):
    frames = frames_for(world, 50)
    for f in frames[:25]:
        f.valid, f.reason = False, "head_yaw"
    result = summarise_task("reading", frames)
    assert not result.ok
    assert "head_yaw" in result.failure_reason and "25/50" in result.failure_reason
    assert result.rejected == {"head_yaw": 25}


def test_relative_blink_and_blur_gates(world):
    frames = frames_for(world, 40)
    for f in frames:
        f.blur_var = 200.0
    frames[3].ear_min *= 0.4          # blink dip
    frames[7].blur_var = 30.0         # motion-blurred frame
    result = summarise_task("task", frames)
    assert result.ok and result.n_valid == 38
    assert result.rejected == {"blink": 1, "blur": 1}


def test_capture_task_with_fake_camera(world):
    cam, head, person = world
    good = head.render(rot_x(-15), np.array([0.0, 0.0, 400.0]), cam)[0]
    seen = []
    result = capture_task(
        "counter", 5.0, source=FakeSource(), tracker=FakeTracker([good]), cam=cam,
        person=person, clock=FakeClock(), on_frame=lambda fr, o, m, t: seen.append(t),
    )
    assert result.ok and result.n_frames == len(seen) > 60
    assert result.median("vertical_deg") == pytest.approx(15.0, abs=0.5)

    lost = FaceObservation(found=False, image_size=(cam.width, cam.height))
    result = capture_task(
        "lost", 5.0, source=FakeSource(), tracker=FakeTracker([good, lost]), cam=cam,
        person=person, clock=FakeClock(),
    )
    assert not result.ok and "face_lost" in result.failure_reason


# ---------------------------------------------------------------- session

def test_session_json_round_trip(world, tmp_path):
    cam, head, person = world
    session = Session(camera=cam, person=person)
    session.add_task(summarise_task("sewing", frames_for(world, 60, 25.0), 5.0))
    session.add_task(summarise_task("failed", []))
    session.notes["near_point_mm"] = 240.0

    path = session.save(str(tmp_path))
    assert path.endswith(".json") and "session_" in path
    with open(path, encoding="utf-8") as fh:
        raw = json.load(fh)                      # strict JSON (no NaN)
    assert raw["schema_version"] == C.SCHEMA_VERSION
    assert raw["constants"]["IRIS_DIAMETER_MM"] == C.IRIS_DIAMETER_MM

    loaded = Session.load(path)
    assert loaded.to_dict() == session.to_dict()
    assert loaded.camera == cam
    assert np.allclose(loaded.person.gaze.primary_gaze_head, person.gaze.primary_gaze_head)
    assert np.allclose(loaded.person.distance.corner_vec_head, person.distance.corner_vec_head)
    assert loaded.tasks[0].ok and not loaded.tasks[1].ok
    assert loaded.tasks[0].lens_points == session.tasks[0].lens_points

    # A reloaded calibration measures identically.
    obs, _ = head.render(rot_x(-10), np.array([0.0, 0.0, 300.0]), cam)
    a, b = measure_frame(obs, cam, person), measure_frame(obs, loaded.camera, loaded.person)
    assert a.distance_mm == pytest.approx(b.distance_mm)
    assert a.eyes["L"].lens_drop_mm == pytest.approx(b.eyes["L"].lens_drop_mm)
