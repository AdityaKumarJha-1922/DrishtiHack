"""Synthetic head + pinhole camera used by the geometry tests (no camera).

A virtual head with known rotation and known 3D eye positions is placed in
front of a virtual camera. Its eyes rotate about their centres of rotation to
fixate the camera, and the landmarks the pipeline needs are projected to
pixels. Ground truth is computed here independently of ``core``'s maths.

Frames are those of core/gaze.py. The "anatomical" head frame A has primary
gaze exactly along -Z. The head rotation REPORTED to the pipeline can be
offset from A by a fixed pitch (``model_pitch_offset_deg``), imitating the
arbitrary forward axis of MediaPipe's face model that the zero-reference
calibration has to remove.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Tuple

import numpy as np

from core import constants as C
from core.camera import CameraCalibration, make_calibration
from core.landmarks import FaceObservation, observation_from_arrays

SIDE = {"L": 1.0, "R": -1.0}


def rot_x(deg: float) -> np.ndarray:
    """Rotation about +X. Positive = face pitches DOWN (chin to chest)."""
    a = np.radians(deg)
    c, s = np.cos(a), np.sin(a)
    return np.array([[1, 0, 0], [0, c, -s], [0, s, c]], dtype=float)


def rot_y(deg: float) -> np.ndarray:
    """Rotation about +Y (down). Positive = face turns toward camera -X."""
    a = np.radians(deg)
    c, s = np.cos(a), np.sin(a)
    return np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]], dtype=float)


def rot_z(deg: float) -> np.ndarray:
    """Rotation about +Z (head roll)."""
    a = np.radians(deg)
    c, s = np.cos(a), np.sin(a)
    return np.array([[c, -s, 0], [s, c, 0], [0, 0, 1]], dtype=float)


def make_camera(f_px: float = 950.0, width: int = 1280, height: int = 720) -> CameraCalibration:
    return make_calibration(0, width, height, f_px)


def project(points_cam: np.ndarray, cam: CameraCalibration) -> np.ndarray:
    """Pinhole projection of (N, 3) cam-frame points to (N, 2) pixels."""
    p = np.atleast_2d(points_cam)
    return np.column_stack([cam.cx + cam.f_px * p[:, 0] / p[:, 2], cam.cy + cam.f_px * p[:, 1] / p[:, 2]])


@dataclass
class Truth:
    """Ground truth for one rendered frame."""

    distance_mm: float
    vertical_deg: Dict[str, float]
    horizontal_deg: Dict[str, float]
    lens_drop_mm: Dict[str, float]
    lens_nasal_mm: Dict[str, float]
    gaze_cam: Dict[str, np.ndarray]
    iris_cam: Dict[str, np.ndarray]


@dataclass
class SyntheticHead:
    """A rigid head; all coordinates in the anatomical head frame A (mm).

    Origin: mid-point between the two centres of rotation.
    """

    half_ipd_mm: float = 32.0
    corner_half_span_mm: float = 45.0
    corner_y_mm: float = 1.0
    corner_setback_mm: float = C.CANTHUS_SETBACK_MM
    iris_diameter_mm: float = C.IRIS_DIAMETER_MM
    model_pitch_offset_deg: float = 0.0

    def cor(self, eye: str) -> np.ndarray:
        return np.array([SIDE[eye] * self.half_ipd_mm, 0.0, 0.0])

    def outer_corner(self, eye: str) -> np.ndarray:
        z = -C.COR_BEHIND_IRIS_MM + self.corner_setback_mm
        return np.array([SIDE[eye] * self.corner_half_span_mm, self.corner_y_mm, z])

    def render(
        self,
        R_head: np.ndarray,
        position_cam: np.ndarray,
        cam: CameraCalibration,
        timestamp_ms: int = 0,
        noise_px: float = 0.0,
        rng: np.random.Generator = None,
    ) -> Tuple[FaceObservation, Truth]:
        """Project the head. ``R_head`` (A -> cam) and ``position_cam`` (the
        mid-CoR point, cam frame) define the pose; eyes fixate the camera."""
        R = np.asarray(R_head, dtype=float)
        T = np.asarray(position_cam, dtype=float)
        to_cam = lambda p: T + R @ p

        pts = np.tile(project(T[None], cam), (C.N_LANDMARKS, 1))
        truth = Truth(0.0, {}, {}, {}, {}, {}, {})
        ranges = []
        for eye in ("R", "L"):
            s = SIDE[eye]
            cor_cam = to_cam(self.cor(eye))
            g = -cor_cam / np.linalg.norm(cor_cam)           # gaze: eye -> camera
            iris = cor_cam + C.COR_BEHIND_IRIS_MM * g
            u = np.cross(R @ np.array([0.0, 1.0, 0.0]), g)   # horizontal, in iris plane
            u /= np.linalg.norm(u)
            v = np.cross(g, u)
            r = 0.5 * self.iris_diameter_mm
            ring = np.array([iris + r * u, iris + r * v, iris - r * u, iris - r * v])
            pts[C.IRIS_CENTER[eye]] = project(iris[None], cam)[0]
            pts[list(C.IRIS_RING[eye])] = project(ring, cam)

            # Eye corners and lids (rigid on the head).
            outer = self.outer_corner(eye)
            inner = np.array([s * 17.0, 1.0, -4.0])
            pts[C.OUTER_CORNER[eye]] = project(to_cam(outer)[None], cam)[0]
            pts[C.INNER_CORNER[eye]] = project(to_cam(inner)[None], cam)[0]
            _, p2, p3, _, p5, p6 = C.EAR_POINTS[eye]
            for idx, (dx, dy) in zip((p2, p3, p5, p6), ((-6, -5), (6, -5), (6, 5), (-6, 5))):
                lid = np.array([s * self.half_ipd_mm + dx, dy, -9.0])
                pts[idx] = project(to_cam(lid)[None], cam)[0]

            # Ground truth in the anatomical head frame.
            g_a = R.T @ g
            vert = np.degrees(np.arctan2(g_a[1], -g_a[2]))
            horiz = np.degrees(np.arctan2(-s * g_a[0], -g_a[2]))
            truth.vertical_deg[eye] = float(vert)
            truth.horizontal_deg[eye] = float(horiz)
            truth.lens_drop_mm[eye] = float(C.LENS_DISTANCE_MM * np.tan(np.radians(vert)))
            truth.lens_nasal_mm[eye] = float(C.LENS_DISTANCE_MM * np.tan(np.radians(horiz)))
            truth.gaze_cam[eye] = g
            truth.iris_cam[eye] = iris
            ranges.append(np.linalg.norm(iris))
        truth.distance_mm = float(np.mean(ranges))

        if noise_px > 0:
            rng = rng or np.random.default_rng(0)
            pts = pts + rng.normal(0.0, noise_px, pts.shape)

        # Rotation reported to the pipeline: model frame H -> cam, where the
        # model frame is pitched by a fixed offset relative to A.
        R_reported = R @ rot_x(self.model_pitch_offset_deg)
        obs = observation_from_arrays(pts, R_reported, (cam.width, cam.height), timestamp_ms)
        return obs, truth

    def zero_reference_frames(self, cam: CameraCalibration, distance_mm: float = 500.0, n: int = 5):
        """Frames for the zero-reference step: camera at eye level, straight ahead."""
        return [self.render(np.eye(3), np.array([0.0, 0.0, distance_mm]), cam, i * 33)[0] for i in range(n)]
