"""MediaPipe FaceLandmarker wrapper -> ``FaceObservation``.

Offline model file
------------------
The model is loaded from a local path (default ``models/face_landmarker.task``)
so nothing is downloaded at run time. If the file is missing, download it once
while online and place it there::

    https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task

IMPORTANT: feed UN-MIRRORED camera frames. Flipping the image before detection
swaps the subject's left/right eyes and breaks the head rotation handedness.
Mirror only the displayed copy.

Frames and units: pixel coordinates are (u right, v down), origin at the
top-left pixel. ``head_rotation`` maps head-frame vectors to camera-frame
vectors; both frames are defined in core/gaze.py.

MediaPipe API surface used (verified on mediapipe 1.2.3, see ENV_REPORT.md) is
confined to ``FaceTracker.__init__``, ``FaceTracker.process`` and the two
adapter functions ``landmarks_to_pixels`` / ``head_rotation_from_mp_matrix``.
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, field
from typing import Dict, Optional, Tuple

import numpy as np

from . import constants as C
from .gaze import head_pose_angles_deg

EYES: Tuple[str, str] = ("R", "L")

#: MediaPipe's face-geometry camera frame is OpenGL style (x right, y UP,
#: z toward the viewer, camera looks along -z) and its canonical face model
#: has y up, z out of the face. Ours (core/gaze.py) has y DOWN and z forward.
#: Conjugating with this flip converts between the two.
_FLIP_YZ = np.diag([1.0, -1.0, -1.0])


@dataclass
class FrameQuality:
    """Per-frame quality verdict.

    ``reason`` is one of: "ok", "face_lost", "head_yaw", "blink", "blur".
    """

    ok: bool
    reason: str = "ok"


@dataclass
class FaceObservation:
    """Everything measured in one frame, in pixels (no metric scale yet).

    Eye keys "R"/"L" are the subject's anatomical right/left.

    Attributes:
        found: False if no face was detected (all arrays are then None/empty).
        timestamp_ms: frame time in milliseconds.
        image_size: (width, height) in pixels.
        landmarks_px: (478, 2) pixel coordinates of every mesh landmark.
        iris_center_px: eye -> (2,) iris-centre pixel.
        iris_ring_px: eye -> (4, 2) iris ring pixels; rows (0, 2) are the
            horizontal pair, rows (1, 3) the vertical pair.
        iris_diameter_px: eye -> {"horizontal", "vertical", "fit"}; "fit" is
            the diameter of a least-squares circle through the ring.
        head_rotation: (3, 3) rotation, head frame -> camera frame.
        head_yaw_deg / head_pitch_deg / head_roll_deg: see
            ``core.gaze.head_pose_angles_deg``.
        ear: eye -> eye aspect ratio (smaller = more closed).
        blur_var: Laplacian variance of the face crop; None if no image given.
        quality: per-frame verdict using the absolute thresholds in constants.
    """

    found: bool
    timestamp_ms: int = 0
    image_size: Tuple[int, int] = (0, 0)
    landmarks_px: Optional[np.ndarray] = None
    iris_center_px: Dict[str, np.ndarray] = field(default_factory=dict)
    iris_ring_px: Dict[str, np.ndarray] = field(default_factory=dict)
    iris_diameter_px: Dict[str, Dict[str, float]] = field(default_factory=dict)
    head_rotation: Optional[np.ndarray] = None
    head_yaw_deg: float = float("nan")
    head_pitch_deg: float = float("nan")
    head_roll_deg: float = float("nan")
    ear: Dict[str, float] = field(default_factory=dict)
    blur_var: Optional[float] = None
    quality: FrameQuality = field(default_factory=lambda: FrameQuality(False, "face_lost"))


# --------------------------------------------------------------------------
# Pure geometry helpers (no MediaPipe, used by the synthetic tests too)
# --------------------------------------------------------------------------

def fit_circle(points: np.ndarray) -> Tuple[np.ndarray, float]:
    """Algebraic least-squares circle through (N, 2) points.

    Solves x^2 + y^2 = 2 a x + 2 b y + c for (a, b, c).

    Returns:
        (centre (2,), diameter) in the units of ``points``.
    """
    p = np.asarray(points, dtype=float)
    A = np.column_stack([2.0 * p[:, 0], 2.0 * p[:, 1], np.ones(len(p))])
    rhs = (p ** 2).sum(axis=1)
    (a, b, c), *_ = np.linalg.lstsq(A, rhs, rcond=None)
    radius = float(np.sqrt(max(c + a * a + b * b, 0.0)))
    return np.array([a, b]), 2.0 * radius


def eye_aspect_ratio(landmarks_px: np.ndarray, eye: str) -> float:
    """Eye aspect ratio (Soukupova & Cech 2016): lid opening / eye width."""
    p1, p2, p3, p4, p5, p6 = (landmarks_px[i] for i in C.EAR_POINTS[eye])
    width = np.linalg.norm(p1 - p4)
    if width < 1e-9:
        return 0.0
    return float((np.linalg.norm(p2 - p6) + np.linalg.norm(p3 - p5)) / (2.0 * width))


def assess_quality(
    found: bool,
    yaw_deg: float,
    ear: Dict[str, float],
    blur_var: Optional[float],
) -> FrameQuality:
    """Absolute per-frame gate: face lost > head yaw > blink > blur."""
    if not found:
        return FrameQuality(False, "face_lost")
    if not np.isfinite(yaw_deg) or abs(yaw_deg) > C.MAX_HEAD_YAW_DEG:
        return FrameQuality(False, "head_yaw")
    if min(ear.get("R", 0.0), ear.get("L", 0.0)) < C.EAR_BLINK_ABS:
        return FrameQuality(False, "blink")
    if blur_var is not None and blur_var < C.BLUR_LAPLACIAN_MIN:
        return FrameQuality(False, "blur")
    return FrameQuality(True, "ok")


def observation_from_arrays(
    landmarks_px: np.ndarray,
    head_rotation: np.ndarray,
    image_size: Tuple[int, int],
    timestamp_ms: int = 0,
    blur_var: Optional[float] = None,
) -> FaceObservation:
    """Build a ``FaceObservation`` from raw arrays (the camera-free entry point).

    Args:
        landmarks_px: (478, 2) pixel coordinates, MediaPipe landmark order.
        head_rotation: (3, 3) head -> camera rotation in OUR convention.
        image_size: (width, height).
        timestamp_ms: frame time.
        blur_var: Laplacian variance of the face crop, or None to skip the gate.
    """
    lm = np.asarray(landmarks_px, dtype=float)
    if lm.shape != (C.N_LANDMARKS, 2):
        raise ValueError(f"expected ({C.N_LANDMARKS}, 2) landmarks, got {lm.shape}")
    R = np.asarray(head_rotation, dtype=float).reshape(3, 3)
    centers, rings, diameters, ear = {}, {}, {}, {}
    for eye in EYES:
        ring = lm[list(C.IRIS_RING[eye])]
        centers[eye] = lm[C.IRIS_CENTER[eye]].copy()
        rings[eye] = ring.copy()
        _, fit_d = fit_circle(ring)
        diameters[eye] = {
            "horizontal": float(np.linalg.norm(ring[0] - ring[2])),
            "vertical": float(np.linalg.norm(ring[1] - ring[3])),
            "fit": float(fit_d),
        }
        ear[eye] = eye_aspect_ratio(lm, eye)
    yaw, pitch, roll = head_pose_angles_deg(R)
    return FaceObservation(
        found=True,
        timestamp_ms=int(timestamp_ms),
        image_size=(int(image_size[0]), int(image_size[1])),
        landmarks_px=lm,
        iris_center_px=centers,
        iris_ring_px=rings,
        iris_diameter_px=diameters,
        head_rotation=R,
        head_yaw_deg=yaw,
        head_pitch_deg=pitch,
        head_roll_deg=roll,
        ear=ear,
        blur_var=blur_var,
        quality=assess_quality(True, yaw, ear, blur_var),
    )


def face_blur_variance(frame_bgr: np.ndarray, landmarks_px: np.ndarray) -> float:
    """Variance of the Laplacian over the face crop (low = motion blur).

    The crop is resized to a fixed width so the value does not depend on how
    large the face is in the frame.
    """
    import cv2

    h, w = frame_bgr.shape[:2]
    x0, y0 = np.floor(landmarks_px.min(axis=0)).astype(int)
    x1, y1 = np.ceil(landmarks_px.max(axis=0)).astype(int)
    x0, y0 = max(x0, 0), max(y0, 0)
    x1, y1 = min(x1, w), min(y1, h)
    if x1 - x0 < 8 or y1 - y0 < 8:
        return 0.0
    roi = cv2.cvtColor(frame_bgr[y0:y1, x0:x1], cv2.COLOR_BGR2GRAY)
    new_h = max(8, int(round(C.BLUR_ROI_WIDTH * roi.shape[0] / roi.shape[1])))
    roi = cv2.resize(roi, (C.BLUR_ROI_WIDTH, new_h), interpolation=cv2.INTER_AREA)
    return float(cv2.Laplacian(roi, cv2.CV_64F).var())


# --------------------------------------------------------------------------
# MediaPipe adapters - the only places that know MediaPipe's conventions
# --------------------------------------------------------------------------

def landmarks_to_pixels(mp_landmarks, width: int, height: int) -> np.ndarray:
    """Adapter: MediaPipe normalised landmarks -> (N, 2) pixel array.

    MediaPipe gives x, y in [0, 1] relative to image width / height.
    """
    return np.array([[p.x * width, p.y * height] for p in mp_landmarks], dtype=float)


def head_rotation_from_mp_matrix(matrix) -> np.ndarray:
    """Adapter: MediaPipe facial transformation matrix -> head->camera rotation.

    MediaPipe returns a 4x4 matrix mapping its canonical face model into an
    OpenGL-style camera frame (x right, y up, z toward the viewer). We take
    the 3x3 block, remove any scale/shear with an SVD, and conjugate with
    diag(1, -1, -1) to reach our frames (core/gaze.py: y down, z forward).

    Verified on the installed model: a frontal face gives ~identity, and a face
    above the image centre has positive MediaPipe y-translation (y is up).
    """
    M = np.asarray(matrix, dtype=float).reshape(4, 4)
    U, _, Vt = np.linalg.svd(M[:3, :3])
    R_mp = U @ Vt
    if np.linalg.det(R_mp) < 0:  # never expected; keep a proper rotation
        U[:, -1] *= -1.0
        R_mp = U @ Vt
    return _FLIP_YZ @ R_mp @ _FLIP_YZ


def default_model_path() -> str:
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    return os.path.join(root, *C.MODEL_RELATIVE_PATH.split("/"))


class FaceTracker:
    """FaceLandmarker in VIDEO mode with iris landmarks + transformation matrix.

    Usage::

        with FaceTracker() as tracker:
            obs = tracker.process(frame_bgr)          # un-mirrored BGR frame
            if obs.quality.ok: ...
    """

    def __init__(self, model_path: Optional[str] = None) -> None:
        model_path = model_path or default_model_path()
        if not os.path.isfile(model_path):
            raise FileNotFoundError(
                f"FaceLandmarker model not found at {model_path}.\n"
                f"Download it once (online) from\n  {C.MODEL_URL}\n"
                f"and save it to that path; afterwards everything runs offline."
            )
        import mediapipe as mp
        from mediapipe.tasks import python
        from mediapipe.tasks.python import vision

        self._mp = mp
        options = vision.FaceLandmarkerOptions(
            base_options=python.BaseOptions(model_asset_path=model_path),
            running_mode=vision.RunningMode.VIDEO,
            output_facial_transformation_matrixes=True,
            num_faces=1,
        )
        self._detector = vision.FaceLandmarker.create_from_options(options)
        self._t0 = time.monotonic()
        self._last_ts = -1

    def process(self, frame_bgr: np.ndarray, timestamp_ms: Optional[int] = None) -> FaceObservation:
        """Run the landmarker on one un-mirrored BGR frame.

        Args:
            frame_bgr: (H, W, 3) uint8 image as delivered by OpenCV.
            timestamp_ms: optional frame time; VIDEO mode needs strictly
                increasing timestamps, so it is bumped if necessary.
        """
        import cv2

        h, w = frame_bgr.shape[:2]
        if timestamp_ms is None:
            timestamp_ms = int((time.monotonic() - self._t0) * 1000.0)
        timestamp_ms = max(int(timestamp_ms), self._last_ts + 1)
        self._last_ts = timestamp_ms

        rgb = np.ascontiguousarray(cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB))
        mp_image = self._mp.Image(image_format=self._mp.ImageFormat.SRGB, data=rgb)
        result = self._detector.detect_for_video(mp_image, timestamp_ms)

        if not result.face_landmarks or not result.facial_transformation_matrixes:
            return FaceObservation(found=False, timestamp_ms=timestamp_ms, image_size=(w, h))
        lm = landmarks_to_pixels(result.face_landmarks[0], w, h)
        if lm.shape[0] < C.N_LANDMARKS:
            raise RuntimeError(
                f"Model returned {lm.shape[0]} landmarks; {C.N_LANDMARKS} (with iris) "
                f"are required. Use the face_landmarker.task model."
            )
        R = head_rotation_from_mp_matrix(result.facial_transformation_matrixes[0])
        return observation_from_arrays(
            lm[: C.N_LANDMARKS], R, (w, h), timestamp_ms,
            blur_var=face_blur_variance(frame_bgr, lm),
        )

    def close(self) -> None:
        self._detector.close()

    def __enter__(self) -> "FaceTracker":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
