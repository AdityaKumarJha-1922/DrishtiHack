"""Shared OpenCV UI helpers for tools/live_demo.py and tools/validate.py."""
from __future__ import annotations

import os
import sys
import time
from typing import List, Optional, Tuple

import cv2
import numpy as np

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core import constants as C  # noqa: E402
from core.camera import (  # noqa: E402
    CameraCalibration, calibrate_focal_interactive, load_calibration, save_calibration,
)
from core.capture import PersonCalibration, calibrate_person  # noqa: E402
from core.landmarks import FaceObservation  # noqa: E402

GREEN, RED, WHITE, YELLOW = (0, 220, 0), (0, 0, 255), (255, 255, 255), (0, 220, 255)


def put_lines(img: np.ndarray, lines, origin=(12, 28), scale: float = 0.6) -> None:
    """Draw outlined text. Each line is a string or (string, bgr_colour)."""
    x, y = origin
    for line in lines:
        text, colour = (line, WHITE) if isinstance(line, str) else line
        # Outline by offset copies: a thicker stroke changes glyph widths in OpenCV 5.
        for dx, dy in ((-1, -1), (1, -1), (-1, 1), (1, 1), (2, 2)):
            cv2.putText(img, text, (x + dx, y + dy), cv2.FONT_HERSHEY_SIMPLEX, scale, (0, 0, 0), 1, cv2.LINE_AA)
        cv2.putText(img, text, (x, y), cv2.FONT_HERSHEY_SIMPLEX, scale, colour, 1, cv2.LINE_AA)
        y += int(28 * scale / 0.6)


def render(frame: np.ndarray, obs: Optional[FaceObservation], lines, mirror: bool) -> np.ndarray:
    """Copy of the frame with iris/corner markers and text.

    Detection always runs on the un-mirrored frame; only this displayed copy
    is flipped, and text is drawn after the flip so it stays readable.
    """
    view = frame.copy()
    if obs is not None and obs.found:
        for eye in ("R", "L"):
            c = obs.iris_center_px[eye]
            d = obs.iris_diameter_px[eye]["fit"]
            cv2.circle(view, (int(round(c[0])), int(round(c[1]))), max(int(round(d / 2)), 1), GREEN, 1, cv2.LINE_AA)
            k = obs.landmarks_px[C.OUTER_CORNER[eye]]
            cv2.circle(view, (int(round(k[0])), int(round(k[1]))), 3, YELLOW, -1, cv2.LINE_AA)
    if mirror:
        view = cv2.flip(view, 1)
    put_lines(view, lines)
    return view


def quality_line(obs: Optional[FaceObservation]) -> Tuple[str, tuple]:
    if obs is None or not obs.found:
        return ("Quality: NO FACE", RED)
    if obs.quality.ok:
        return (f"Quality: OK   (sharpness {obs.blur_var:.0f}, eye-open {min(obs.ear.values()):.2f})", GREEN)
    return (f"Quality: REJECT - {obs.quality.reason}   (sharpness {obs.blur_var:.0f}, "
            f"eye-open {min(obs.ear.values()):.2f}, yaw {obs.head_yaw_deg:+.0f})", RED)


def ensure_camera_calibration(
    cap, camera_index: int, width: int, height: int, a4_distance_cm: float, force: bool = False
) -> Optional[CameraCalibration]:
    """Load the stored calibration for this camera + resolution, or run the A4 step."""
    calib = None if force else load_calibration(camera_index, width, height)
    if calib is not None:
        print(f"[calibration] loaded {calib.key}: f_px = {calib.f_px:.1f} ({calib.method}, {calib.created})")
        return calib
    print(f"[calibration] no calibration for cam{camera_index} at {width}x{height}: A4 step")
    calib = calibrate_focal_interactive(cap, camera_index, a4_distance_cm * 10.0)
    if calib is not None:
        print(f"[calibration] saved to {save_calibration(calib)}")
    return calib


def collect_observations(
    cap, tracker, window: str, seconds: float, lines, mirror: bool
) -> List[FaceObservation]:
    """Grab ``seconds`` of observations while showing a progress line."""
    out: List[FaceObservation] = []
    start = time.monotonic()
    while time.monotonic() - start < seconds:
        ok, frame = cap.read()
        if not ok or frame is None:
            continue
        obs = tracker.process(frame)
        out.append(obs)
        left = seconds - (time.monotonic() - start)
        cv2.imshow(window, render(frame, obs, list(lines) + [(f"Hold still... {left:.1f} s", YELLOW)], mirror))
        cv2.waitKey(1)
    return out


def run_zero_reference(
    cap, tracker, cam: CameraCalibration, window: str, mirror: bool
) -> Optional[Tuple[PersonCalibration, List[FaceObservation]]]:
    """Zero-reference step (Stage A distance + primary gaze).

    Returns (calibration, the observations it was fitted on) or None if the
    user quits. The observations are kept for the optional near-pose refinement.
    """
    message = ""
    while True:
        ok, frame = cap.read()
        if not ok or frame is None:
            continue
        obs = tracker.process(frame)
        lines = [
            "ZERO REFERENCE: camera at EYE LEVEL, glasses OFF, head upright",
            "Sit ~50 cm away and look straight into the camera lens",
            "SPACE = calibrate (hold still 1 s)    Q = quit",
            quality_line(obs),
        ]
        if message:
            lines.append((message, RED))
        cv2.imshow(window, render(frame, obs, lines, mirror))
        key = cv2.waitKey(1) & 0xFF
        if key in (ord("q"), 27):
            return None
        if key != ord(" "):
            continue
        observations = collect_observations(cap, tracker, window, C.CALIBRATION_SECONDS, lines[:2], mirror)
        good = [o for o in observations if o.found and o.quality.ok]
        if len(good) < C.MIN_VALID_FRAMES:
            message = f"Only {len(good)} good frames - check light, face the camera, try again"
            continue
        person = calibrate_person(good, cam)
        d = person.distance
        print(f"[zero-ref] {len(good)} frames: distance {d.iris_distance_mm / 10:.1f} cm, "
              f"corner span {d.span_mm:.1f} mm, primary gaze (head frame) "
              f"{np.round(person.gaze.primary_gaze_head, 3)}")
        return person, good
