"""Camera opening and one-shot focal-length calibration.

Pinhole model used everywhere in ``core`` (camera frame, see core/gaze.py):

    u = cx + f_px * X / Z          v = cy + f_px * Y / Z

ASSUMPTIONS (stated once, used everywhere):
  * square pixels (one focal length ``f_px`` for both axes),
  * principal point at the image centre (cx = (w-1)/2, cy = (h-1)/2),
  * no lens distortion (webcams are close enough near the image centre).

Focal length comes from one photo of an A4 sheet (long side 297 mm) held flat,
facing the camera, at a tape-measured distance:

    f_px = long_side_px * distance_mm / 297
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass
from typing import Optional, Tuple

import numpy as np

from . import constants as C


class CameraError(RuntimeError):
    """Camera could not be opened or does not deliver a usable resolution."""


class ResolutionMismatchError(CameraError):
    """The live resolution differs from the one the calibration was made at."""


@dataclass
class CameraCalibration:
    """Pinhole intrinsics for one camera at one resolution.

    Attributes:
        camera_index: OpenCV device index the calibration belongs to.
        width, height: frame size in pixels the calibration is valid for.
        f_px: focal length in pixels.
        cx, cy: principal point in pixels (assumed image centre).
        method: "a4_auto", "a4_manual" or "synthetic".
        a4_px: measured long-side length of the A4 sheet in pixels (0 if n/a).
        a4_distance_mm: tape-measured camera-to-sheet distance (0 if n/a).
        created: ISO timestamp.
    """

    camera_index: int
    width: int
    height: int
    f_px: float
    cx: float
    cy: float
    method: str = "synthetic"
    a4_px: float = 0.0
    a4_distance_mm: float = 0.0
    created: str = ""

    @property
    def key(self) -> str:
        """Storage key: camera index + resolution."""
        return calibration_key(self.camera_index, self.width, self.height)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "CameraCalibration":
        return cls(**{k: d[k] for k in cls.__dataclass_fields__ if k in d})


def calibration_key(camera_index: int, width: int, height: int) -> str:
    """Key under which a calibration is stored, e.g. ``cam0_1280x720``."""
    return f"cam{int(camera_index)}_{int(width)}x{int(height)}"


def make_calibration(
    camera_index: int,
    width: int,
    height: int,
    f_px: float,
    method: str = "synthetic",
    a4_px: float = 0.0,
    a4_distance_mm: float = 0.0,
) -> CameraCalibration:
    """Build a calibration with the principal point at the image centre."""
    if not np.isfinite(f_px) or f_px <= 0:
        raise ValueError(f"focal length must be positive, got {f_px}")
    return CameraCalibration(
        camera_index=int(camera_index),
        width=int(width),
        height=int(height),
        f_px=float(f_px),
        cx=(width - 1) / 2.0,
        cy=(height - 1) / 2.0,
        method=method,
        a4_px=float(a4_px),
        a4_distance_mm=float(a4_distance_mm),
        created=time.strftime("%Y-%m-%dT%H:%M:%S"),
    )


def focal_from_a4(long_side_px: float, distance_mm: float) -> float:
    """Focal length in pixels: ``f_px = px * distance_mm / 297``."""
    if long_side_px <= 0 or distance_mm <= 0:
        raise ValueError("pixel size and distance must be positive")
    return float(long_side_px) * float(distance_mm) / C.A4_HEIGHT_MM


# --------------------------------------------------------------------------
# Persistence
# --------------------------------------------------------------------------

def default_data_dir() -> str:
    """``<repo>/data`` (created on demand)."""
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    path = os.path.join(root, C.DATA_DIR_NAME)
    os.makedirs(path, exist_ok=True)
    return path


def default_calibration_path() -> str:
    return os.path.join(default_data_dir(), C.CAMERA_CALIBRATION_FILE)


def save_calibration(calib: CameraCalibration, path: Optional[str] = None) -> str:
    """Insert/replace ``calib`` in the calibration JSON (keyed by cam+resolution)."""
    path = path or default_calibration_path()
    store = {}
    if os.path.isfile(path):
        with open(path, "r", encoding="utf-8") as fh:
            store = json.load(fh)
    store[calib.key] = calib.to_dict()
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(store, fh, indent=2)
    return path


def load_calibration(
    camera_index: int, width: int, height: int, path: Optional[str] = None
) -> Optional[CameraCalibration]:
    """Return the stored calibration for this camera + resolution, or None."""
    path = path or default_calibration_path()
    if not os.path.isfile(path):
        return None
    with open(path, "r", encoding="utf-8") as fh:
        store = json.load(fh)
    entry = store.get(calibration_key(camera_index, width, height))
    return CameraCalibration.from_dict(entry) if entry else None


def require_matching_resolution(calib: CameraCalibration, width: int, height: int) -> None:
    """Refuse to measure if the frame size differs from the calibrated one.

    Raises:
        ResolutionMismatchError: f_px is only valid at the calibrated resolution.
    """
    if (int(width), int(height)) != (calib.width, calib.height):
        raise ResolutionMismatchError(
            f"Camera calibrated at {calib.width}x{calib.height} but frames are "
            f"{width}x{height}. Re-run the A4 calibration at this resolution."
        )


# --------------------------------------------------------------------------
# Camera opening
# --------------------------------------------------------------------------

def open_camera(
    camera_index: int = 0,
    width: int = C.MIN_FRAME_WIDTH,
    height: int = C.MIN_FRAME_HEIGHT,
    allow_lower: bool = False,
):
    """Open a camera, request ``width x height`` and report what was obtained.

    The default (MSMF on Windows) backend is used: it gave a steady 30 FPS at
    1280x720 on the project laptop, DirectShow only 10 FPS (see ENV_REPORT.md).

    Returns:
        (cap, actual_width, actual_height) - sizes are read from a real frame,
        not from the driver's claim.

    Raises:
        CameraError: cannot open/read, or resolution below 1280x720 and
            ``allow_lower`` is False.
    """
    import cv2

    cap = cv2.VideoCapture(int(camera_index))
    if not cap.isOpened():
        raise CameraError(f"Cannot open camera index {camera_index}")
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
    frame = None
    for _ in range(10):  # warm-up; first frames are often empty or dark
        ok, f = cap.read()
        if ok and f is not None:
            frame = f
    if frame is None:
        cap.release()
        raise CameraError(f"Camera {camera_index} opened but delivers no frames")
    actual_h, actual_w = frame.shape[:2]
    print(f"[camera] requested {width}x{height}, obtained {actual_w}x{actual_h}")
    if (actual_w < C.MIN_FRAME_WIDTH or actual_h < C.MIN_FRAME_HEIGHT) and not allow_lower:
        cap.release()
        raise CameraError(
            f"Camera delivers {actual_w}x{actual_h}; at least "
            f"{C.MIN_FRAME_WIDTH}x{C.MIN_FRAME_HEIGHT} is required for iris sizing."
        )
    return cap, int(actual_w), int(actual_h)


# --------------------------------------------------------------------------
# A4 detection
# --------------------------------------------------------------------------

def _order_quad(pts: np.ndarray) -> np.ndarray:
    """Order 4 points counter-clockwise around their centroid."""
    c = pts.mean(axis=0)
    ang = np.arctan2(pts[:, 1] - c[1], pts[:, 0] - c[0])
    return pts[np.argsort(ang)]


def quad_side_lengths(quad: np.ndarray) -> Tuple[float, float]:
    """(long_side_px, short_side_px): means of the two opposite-side pairs."""
    q = _order_quad(np.asarray(quad, dtype=float).reshape(4, 2))
    sides = np.linalg.norm(np.roll(q, -1, axis=0) - q, axis=1)
    a = 0.5 * (sides[0] + sides[2])
    b = 0.5 * (sides[1] + sides[3])
    return (max(a, b), min(a, b))


def detect_a4(frame_bgr: np.ndarray) -> Optional[Tuple[float, np.ndarray]]:
    """Find a bright A4-shaped quadrilateral in the frame.

    Works when the white sheet is the largest bright 4-sided region with a
    long/short ratio near 297/210 (within 15 %), on a darker background.

    Returns:
        (long_side_px, corners[4, 2]) or None if no plausible sheet is found.
    """
    import cv2

    gray = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2GRAY)
    gray = cv2.GaussianBlur(gray, (5, 5), 0)
    _, mask = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    frame_area = frame_bgr.shape[0] * frame_bgr.shape[1]
    target = C.A4_HEIGHT_MM / C.A4_WIDTH_MM
    best = None
    for cnt in contours:
        area = cv2.contourArea(cnt)
        if area < 0.02 * frame_area:
            continue
        hull = cv2.convexHull(cnt)
        approx = cv2.approxPolyDP(hull, 0.02 * cv2.arcLength(hull, True), True)
        if len(approx) != 4:
            continue
        quad = approx.reshape(4, 2).astype(float)
        long_px, short_px = quad_side_lengths(quad)
        if short_px <= 0 or abs(long_px / short_px - target) > 0.15 * target:
            continue
        if best is None or area > best[0]:
            best = (area, long_px, quad)
    if best is None:
        return None
    return float(best[1]), best[2]


def calibrate_focal_interactive(
    cap,
    camera_index: int,
    distance_mm: float,
    window: str = "Nayan Mitra - A4 calibration",
) -> Optional[CameraCalibration]:
    """Interactive A4 step. Returns a calibration, or None if cancelled.

    Hold the A4 sheet flat, facing the camera, long side visible, at exactly
    ``distance_mm`` from the camera lens (tape measure).

    Keys:
        SPACE  accept the automatically detected sheet (green outline)
        M      manual fallback: freezes the frame; click the two ends of one
               297 mm (long) edge, ENTER to accept, R to redo the clicks
        Q/ESC  cancel
    """
    import cv2

    cv2.namedWindow(window)
    result: Optional[Tuple[float, str]] = None
    while result is None:
        ok, frame = cap.read()
        if not ok or frame is None:
            continue
        h, w = frame.shape[:2]
        det = detect_a4(frame)
        view = frame.copy()
        if det is not None:
            long_px, quad = det
            cv2.polylines(view, [_order_quad(quad).astype(np.int32)], True, (0, 255, 0), 2)
            f_est = focal_from_a4(long_px, distance_mm)
            msg = f"A4 found: {long_px:.0f} px -> f = {f_est:.0f} px.  SPACE = accept"
        else:
            msg = "A4 not found (need white sheet on darker background)"
        _put_lines(view, [
            f"Hold A4 flat, facing camera, at {distance_mm / 10:.0f} cm (tape measure)",
            msg,
            "M = click manually   Q = cancel",
        ])
        cv2.imshow(window, view)
        key = cv2.waitKey(1) & 0xFF
        if key in (ord("q"), 27):
            cv2.destroyWindow(window)
            return None
        if key == ord(" ") and det is not None:
            result = (det[0], "a4_auto")
        elif key == ord("m"):
            px = _manual_long_side(frame, window)
            if px is not None:
                result = (px, "a4_manual")
    cv2.destroyWindow(window)
    long_px, method = result
    calib = make_calibration(
        camera_index, w, h, focal_from_a4(long_px, distance_mm),
        method=method, a4_px=long_px, a4_distance_mm=distance_mm,
    )
    print(f"[camera] {method}: A4 long side {long_px:.1f} px at {distance_mm:.0f} mm "
          f"-> f_px = {calib.f_px:.1f}")
    return calib


def _manual_long_side(frame_bgr: np.ndarray, window: str) -> Optional[float]:
    """Mouse-click fallback: two clicks on the ends of a 297 mm edge."""
    import cv2

    clicks: list = []

    def on_mouse(event, x, y, flags, param):
        if event == cv2.EVENT_LBUTTONDOWN and len(clicks) < 2:
            clicks.append((x, y))

    cv2.setMouseCallback(window, on_mouse)
    try:
        while True:
            view = frame_bgr.copy()
            for p in clicks:
                cv2.circle(view, p, 5, (0, 0, 255), -1)
            lines = ["Click both ends of one LONG (297 mm) edge of the sheet"]
            if len(clicks) == 2:
                cv2.line(view, clicks[0], clicks[1], (0, 0, 255), 2)
                px = float(np.hypot(clicks[0][0] - clicks[1][0], clicks[0][1] - clicks[1][1]))
                lines.append(f"{px:.0f} px.  ENTER = accept   R = redo   Q = back")
            else:
                lines.append("R = redo   Q = back")
            _put_lines(view, lines)
            cv2.imshow(window, view)
            key = cv2.waitKey(20) & 0xFF
            if key in (ord("q"), 27):
                return None
            if key == ord("r"):
                clicks.clear()
            if key in (13, 10) and len(clicks) == 2 and px > 10:
                return px
    finally:
        cv2.setMouseCallback(window, lambda *a: None)


def _put_lines(img: np.ndarray, lines, origin=(12, 28), scale: float = 0.6) -> None:
    """Draw outlined text lines (readable on any background)."""
    import cv2

    x, y = origin
    for line in lines:
        # Outline by offset copies: a thicker stroke changes glyph widths in OpenCV 5.
        for dx, dy in ((-1, -1), (1, -1), (-1, 1), (1, 1), (2, 2)):
            cv2.putText(img, line, (x + dx, y + dy), cv2.FONT_HERSHEY_SIMPLEX, scale, (0, 0, 0), 1, cv2.LINE_AA)
        cv2.putText(img, line, (x, y), cv2.FONT_HERSHEY_SIMPLEX, scale, (255, 255, 255), 1, cv2.LINE_AA)
        y += int(30 * scale / 0.6)
