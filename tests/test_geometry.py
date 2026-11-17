"""Synthetic geometry tests for the measurement core (no camera needed).

Tolerances from the Module 1 brief:
    distance within 1 %, eye-in-head angles within 0.5 deg, lens point within 0.3 mm.
"""
from __future__ import annotations

import numpy as np
import pytest

from core import constants as C
from core.capture import calibrate_person, measure_frame
from core.distance import (
    fit_distance_model, iris_range_mm, pinhole_depth_mm, pixel_rays, refine_setback, track_eyes,
)
from core.gaze import (
    FORWARD, GazeReference, eye_in_head_angles_deg, head_pose_angles_deg, lens_point_mm,
    rotation_between,
)
from core.landmarks import fit_circle, head_rotation_from_mp_matrix
from tests.synthetic import SyntheticHead, make_camera, project, rot_x, rot_y, rot_z

DIST_TOL = 0.01     # relative
ANGLE_TOL = 0.5     # degrees
LENS_TOL = 0.3      # mm


@pytest.fixture(params=[0.0, 8.0], ids=["model_axis_exact", "model_axis_pitched_8deg"])
def setup(request):
    """Camera, head and a person calibration from a clean zero-reference step."""
    cam = make_camera()
    head = SyntheticHead(model_pitch_offset_deg=request.param)
    person = calibrate_person(head.zero_reference_frames(cam), cam)
    return cam, head, person


def check(setup, R_head, position, dist_tol=DIST_TOL):
    """Render a pose, run the pipeline, assert all tolerances; return both."""
    cam, head, person = setup
    obs, truth = head.render(R_head, np.asarray(position, dtype=float), cam)
    m = measure_frame(obs, cam, person)
    assert m.distance_mm == pytest.approx(truth.distance_mm, rel=dist_tol)
    assert m.demand_D == pytest.approx(1000.0 / truth.distance_mm, rel=dist_tol)
    for eye in ("R", "L"):
        e = m.eyes[eye]
        assert e.vertical_deg == pytest.approx(truth.vertical_deg[eye], abs=ANGLE_TOL)
        assert e.horizontal_deg == pytest.approx(truth.horizontal_deg[eye], abs=ANGLE_TOL)
        assert e.lens_drop_mm == pytest.approx(truth.lens_drop_mm[eye], abs=LENS_TOL)
        assert e.lens_nasal_mm == pytest.approx(truth.lens_nasal_mm[eye], abs=LENS_TOL)
        assert np.allclose(e.eye_position_cam, truth.iris_cam[eye], atol=0.01 * truth.distance_mm)
    return m, truth


# ---------------------------------------------------------------- basics

def test_pinhole_formula():
    assert pinhole_depth_mm(1000.0, 11.7, 23.4) == pytest.approx(500.0)


def test_pixel_rays_centre_and_unit():
    cam = make_camera()
    assert np.allclose(pixel_rays(np.array([cam.cx, cam.cy]), cam), [0, 0, 1])
    rays = pixel_rays(np.array([[0.0, 0.0], [1279.0, 719.0]]), cam)
    assert np.allclose(np.linalg.norm(rays, axis=1), 1.0)
    assert rays[0, 0] < 0 and rays[0, 1] < 0 and rays[1, 0] > 0 and rays[1, 1] > 0


def test_fit_circle_exact():
    ang = np.radians([0, 90, 180, 270])
    pts = np.column_stack([5 + 7 * np.cos(ang), -3 + 7 * np.sin(ang)])
    centre, diameter = fit_circle(pts)
    assert np.allclose(centre, [5, -3]) and diameter == pytest.approx(14.0)


def test_rotation_between():
    a, b = np.array([0.1, -0.2, -1.0]), np.array([0.0, 0.0, -1.0])
    Q = rotation_between(a, b)
    assert np.allclose(Q @ (a / np.linalg.norm(a)), b)
    assert np.allclose(Q @ Q.T, np.eye(3)) and np.linalg.det(Q) == pytest.approx(1.0)
    assert np.allclose(rotation_between(b, b), np.eye(3))


def test_head_pose_angle_signs():
    assert np.allclose(head_pose_angles_deg(np.eye(3)), 0.0)
    yaw, pitch, roll = head_pose_angles_deg(rot_x(10))
    assert pitch == pytest.approx(10) and yaw == pytest.approx(0)       # chin down = +pitch
    yaw, pitch, roll = head_pose_angles_deg(rot_y(-12))
    assert yaw == pytest.approx(12) and pitch == pytest.approx(0)       # toward image right = +yaw


def test_mediapipe_matrix_adapter():
    """OpenGL-style (y up, z toward viewer) -> ours (y down, z forward)."""
    assert np.allclose(head_rotation_from_mp_matrix(np.eye(4)), np.eye(3))
    M = np.eye(4)
    M[:3, :3] = 2.5 * rot_x(20)          # scale must be stripped
    M[:3, 3] = [1, 22, -65]              # translation must be ignored
    assert np.allclose(head_rotation_from_mp_matrix(M), rot_x(20))
    M[:3, :3] = rot_y(15)
    R = head_rotation_from_mp_matrix(M)
    assert np.allclose(R, rot_y(-15)) and np.linalg.det(R) == pytest.approx(1.0)


def test_angle_and_lens_sign_conventions():
    ref = GazeReference(FORWARD)
    down = np.array([0.0, np.tan(np.radians(10)), -1.0])          # +Y = down
    for eye in ("R", "L"):
        v, h = eye_in_head_angles_deg(down, ref, eye)
        assert v == pytest.approx(10) and h == pytest.approx(0)
        drop, nasal = lens_point_mm(down, ref, eye)
        assert drop == pytest.approx(C.LENS_DISTANCE_MM * np.tan(np.radians(10)))
        assert nasal == pytest.approx(0)
    toward_minus_x = np.array([-np.tan(np.radians(5)), 0.0, -1.0])  # subject's right
    assert eye_in_head_angles_deg(toward_minus_x, ref, "L")[1] == pytest.approx(5)    # nasal for L
    assert eye_in_head_angles_deg(toward_minus_x, ref, "R")[1] == pytest.approx(-5)   # temporal for R
    assert lens_point_mm(toward_minus_x, ref, "L")[1] > 0 > lens_point_mm(toward_minus_x, ref, "R")[1]


def test_lens_point_with_pantoscopic_tilt():
    ref = GazeReference(FORWARD)
    assert np.allclose(lens_point_mm(FORWARD, ref, "R", pantoscopic_tilt_deg=8.0), 0.0)
    down = np.array([0.0, np.tan(np.radians(20)), -1.0])
    flat = lens_point_mm(down, ref, "R")[0]
    tilted = lens_point_mm(down, ref, "R", pantoscopic_tilt_deg=8.0)[0]
    assert 0 < tilted < flat      # lens bottom is closer to the eye, so less drop
    assert np.isnan(lens_point_mm(-FORWARD, ref, "R")[0])


# ---------------------------------------------------------------- distance

def test_stage_a_iris_distance_exact_even_off_axis():
    cam, head = make_camera(), SyntheticHead()
    for pos in ([0, 0, 500], [150, -80, 400], [-60, 40, 200]):
        obs, truth = head.render(np.eye(3), np.array(pos, dtype=float), cam)
        for eye in ("R", "L"):
            assert iris_range_mm(obs, cam, eye) == pytest.approx(
                np.linalg.norm(truth.iris_cam[eye]), rel=1e-6)


def test_person_span_recovered():
    cam, head = make_camera(), SyntheticHead()
    model = fit_distance_model(head.zero_reference_frames(cam), cam)
    assert model.span_mm == pytest.approx(2 * head.corner_half_span_mm, rel=0.002)
    assert model.iris_distance_mm == pytest.approx(np.hypot(32, 500) - C.COR_BEHIND_IRIS_MM, rel=1e-4)


@pytest.mark.parametrize("d_mm", [150, 200, 300, 400, 500, 600, 700])
def test_distance_near_to_far(setup, d_mm):
    """Extreme near (15 cm) to far (70 cm), straight ahead."""
    m, truth = check(setup, np.eye(3), [0, 0, d_mm])
    assert truth.distance_mm == pytest.approx(np.hypot(32, d_mm) - C.COR_BEHIND_IRIS_MM, rel=1e-6)


@pytest.mark.parametrize("yaw", [-18, -10, 10, 18])
def test_distance_corrected_for_head_yaw(setup, yaw):
    check(setup, rot_y(yaw), [0, 0, 400])


# ---------------------------------------------------------------- gaze

def test_zero_reference_pose_reads_zero(setup):
    m, truth = check(setup, np.eye(3), [0, 0, 500])
    for eye in ("R", "L"):
        assert abs(m.eyes[eye].vertical_deg) < 0.05
        assert abs(m.eyes[eye].lens_drop_mm) < 0.05
        # Convergence onto a target 50 cm away shows as a nasal shift.
        assert m.eyes[eye].horizontal_deg == pytest.approx(np.degrees(np.arctan2(32, 500)), abs=0.05)


@pytest.mark.parametrize("pitch", [-20, -10, 10, 20])
def test_head_pitch_with_fixed_target(setup, pitch):
    """Tilting the head while fixating a fixed camera: gaze in space must not
    move, the lens point must."""
    pos = [0, 0, 400]
    m0, _ = check(setup, np.eye(3), pos)
    m1, _ = check(setup, rot_x(pitch), pos)
    expected_drop = C.LENS_DISTANCE_MM * np.tan(np.radians(-pitch))   # chin up -> gaze lower in lens
    for eye in ("R", "L"):
        cos = float(m0.eyes[eye].gaze_cam @ m1.eyes[eye].gaze_cam)
        assert np.degrees(np.arccos(np.clip(cos, -1, 1))) < 0.05      # gaze in space fixed
        assert m1.eyes[eye].vertical_deg == pytest.approx(-pitch, abs=ANGLE_TOL)
        assert m1.eyes[eye].lens_drop_mm == pytest.approx(expected_drop, abs=LENS_TOL)
        assert abs(m1.eyes[eye].lens_drop_mm - m0.eyes[eye].lens_drop_mm) > 4.0   # it moved


def test_pure_downgaze_camera_below_untilted(setup):
    """Head upright, camera 90 mm below eye level (face high in the image)."""
    m, truth = check(setup, np.eye(3), [0, -90, 400])
    expected = np.degrees(np.arctan2(90, 400))
    for eye in ("R", "L"):
        assert m.eyes[eye].vertical_deg == pytest.approx(expected, abs=ANGLE_TOL)
        assert m.eyes[eye].lens_drop_mm > 5.0


@pytest.mark.parametrize("tilt", [15, 30, 40])
def test_pure_downgaze_camera_below_tilted_up(setup, tilt):
    """Phone lying low and tilted up at an upright head: in the camera frame the
    head appears pitched back by the tilt, the eyes look down by the tilt."""
    m, _ = check(setup, rot_x(-tilt), [0, 0, 350])
    for eye in ("R", "L"):
        assert m.eyes[eye].vertical_deg == pytest.approx(tilt, abs=ANGLE_TOL)
        assert m.eyes[eye].lens_drop_mm == pytest.approx(
            C.LENS_DISTANCE_MM * np.tan(np.radians(tilt)), abs=LENS_TOL)


def test_more_drop_for_lower_target(setup):
    drops = [check(setup, np.eye(3), [0, -y, 400])[0].eyes["R"].lens_drop_mm for y in (0, 40, 80, 120)]
    assert all(b > a + 1.0 for a, b in zip(drops, drops[1:]))


def test_side_target_nasal_shift(setup):
    """Head at camera +X = camera on the subject's right: the LEFT eye turns
    toward the nose (positive), the RIGHT eye away from it (negative)."""
    m, truth = check(setup, np.eye(3), [120, 0, 400])
    assert m.eyes["L"].horizontal_deg > 10 and m.eyes["L"].lens_nasal_mm > 4
    assert m.eyes["R"].horizontal_deg < -8 and m.eyes["R"].lens_nasal_mm < -3
    assert abs(m.eyes["L"].vertical_deg) < ANGLE_TOL
    mirrored, _ = check(setup, np.eye(3), [-120, 0, 400])
    assert mirrored.eyes["R"].horizontal_deg == pytest.approx(m.eyes["L"].horizontal_deg, abs=0.05)


@pytest.mark.parametrize("pose", [
    (rot_y(12) @ rot_x(-20) @ rot_z(5), [40, -60, 330]),
    (rot_y(-15) @ rot_x(10) @ rot_z(-8), [-100, 30, 250]),
    (rot_x(-35) @ rot_z(3), [20, 10, 160]),
    (rot_y(8) @ rot_x(-10), [90, -50, 680]),
])
def test_combined_poses(setup, pose):
    check(setup, *pose)


# ---------------------------------------------------------------- robustness

def test_refine_setback_recovers_person_value():
    """A head whose corners sit deeper than the default assumption: the default
    model drifts at near distance, the two-pose refinement fixes it."""
    cam = make_camera()
    head = SyntheticHead(corner_setback_mm=15.0)
    far = head.zero_reference_frames(cam, 500.0)
    near = [head.render(np.eye(3), np.array([0.0, 0.0, 250.0]), cam)[0]]
    obs, truth = head.render(np.eye(3), np.array([0.0, 0.0, 150.0]), cam)

    default_err = abs(track_eyes(obs, cam, fit_distance_model(far, cam)).distance_mm - truth.distance_mm)
    refined = refine_setback(far, near, cam)
    refined_err = abs(track_eyes(obs, cam, refined).distance_mm - truth.distance_mm)
    assert default_err / truth.distance_mm > 0.02
    assert refined.setback_mm == pytest.approx(15.0, abs=0.2)
    assert refined_err / truth.distance_mm < 0.002


def test_pixel_noise_is_tolerated():
    """0.3 px landmark noise, 30-frame calibration, medians over 60 frames."""
    rng = np.random.default_rng(42)
    cam, head = make_camera(), SyntheticHead()
    calib = [head.render(np.eye(3), np.array([0.0, 0.0, 500.0]), cam, i, 0.3, rng)[0] for i in range(30)]
    person = calibrate_person(calib, cam)
    R, pos = rot_x(-25), np.array([0.0, 0.0, 350.0])
    truth = head.render(R, pos, cam)[1]
    ms = [measure_frame(head.render(R, pos, cam, i, 0.3, rng)[0], cam, person) for i in range(60)]
    dist = np.median([m.distance_mm for m in ms])
    vert = np.median([m.eyes["R"].vertical_deg for m in ms])
    assert dist == pytest.approx(truth.distance_mm, rel=0.03)
    assert vert == pytest.approx(truth.vertical_deg["R"], abs=0.5)


def test_yaw_beyond_limit_is_flagged():
    cam, head = make_camera(), SyntheticHead()
    obs, _ = head.render(rot_y(25), np.array([0.0, 0.0, 400.0]), cam)
    assert not obs.quality.ok and obs.quality.reason == "head_yaw"
    assert obs.head_yaw_deg == pytest.approx(-25, abs=0.01)


def test_synthetic_projection_is_a_pinhole():
    cam = make_camera()
    px = project(np.array([[100.0, -50.0, 500.0]]), cam)[0]
    assert px == pytest.approx([cam.cx + 950 * 0.2, cam.cy - 950 * 0.1])
