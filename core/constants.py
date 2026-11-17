"""Named constants for the Nayan Mitra measurement core.

Every physical / anatomical number used anywhere in ``core`` lives here, with
its source or the assumption behind it.  None of these are measured on the
patient unless stated; treat them as configurable defaults, not truth.

Units: millimetres, degrees, pixels unless the name says otherwise.
"""
from __future__ import annotations

# --------------------------------------------------------------------------
# Anatomy (ASSUMPTIONS - population-typical values, not patient measurements)
# --------------------------------------------------------------------------

#: Horizontal visible iris diameter. ASSUMPTION: population average given in
#: the project brief (also the value used by MediaPipe Iris). Individual eyes
#: differ by several percent; that error scales every distance linearly.
IRIS_DIAMETER_MM: float = 11.7

#: Eye centre of rotation (CoR) behind the corneal apex. ASSUMPTION from the
#: project brief (standard spectacle-optics convention).
COR_BEHIND_APEX_MM: float = 13.5

#: Back-vertex distance: corneal apex to spectacle lens. ASSUMPTION from the
#: project brief (standard fitting value).
VERTEX_DISTANCE_MM: float = 12.0

#: Lens plane distance in front of the CoR = 13.5 + 12.0 = 25.5 mm.
LENS_DISTANCE_MM: float = COR_BEHIND_APEX_MM + VERTEX_DISTANCE_MM

#: Pantoscopic tilt of the lens plane (bottom of lens toward the cheek).
#: ASSUMPTION from the project brief: no tilt. Supported by the maths if changed.
PANTOSCOPIC_TILT_DEG: float = 0.0

#: Depth of the visible iris plane behind the corneal apex. ASSUMPTION: a
#: round geometric figure of the order of the anterior chamber depth. It is
#: only used to place the CoR relative to the *observed* iris centre; a 1 mm
#: error here moves reported distances by 1 mm and does not affect angles.
IRIS_PLANE_BEHIND_APEX_MM: float = 3.0

#: Distance from the observed iris centre back to the CoR along the gaze line.
COR_BEHIND_IRIS_MM: float = COR_BEHIND_APEX_MM - IRIS_PLANE_BEHIND_APEX_MM

#: How far the outer eye corners (MediaPipe landmarks 33 / 263) sit behind the
#: iris plane, along the head's front-back axis. ASSUMPTION: a rough geometric
#: guess, NOT a clinical statistic. It only matters when the tracked distance
#: differs from the calibration distance (error ~ setback_error * (1 - d/d_cal)).
#: ``core.distance.refine_setback`` replaces it with a per-person value from a
#: second, closer calibration pose.
CANTHUS_SETBACK_MM: float = 8.0

# --------------------------------------------------------------------------
# Camera / calibration target
# --------------------------------------------------------------------------

#: Long side of an ISO A4 sheet (ISO 216: 210 x 297 mm).
A4_HEIGHT_MM: float = 297.0
#: Short side of an ISO A4 sheet.
A4_WIDTH_MM: float = 210.0

#: Minimum capture resolution. Below this the iris is too few pixels wide.
MIN_FRAME_WIDTH: int = 1280
MIN_FRAME_HEIGHT: int = 720

# --------------------------------------------------------------------------
# MediaPipe FaceLandmarker landmark indices (478-point mesh with iris)
# "R" / "L" are ALWAYS the subject's anatomical right / left eye. In an
# un-mirrored camera image the subject's right eye is on the image left.
# Verified on the installed model: 468 lies between landmarks 33 and 133.
# --------------------------------------------------------------------------

N_LANDMARKS: int = 478

IRIS_CENTER = {"R": 468, "L": 473}
#: Iris ring landmarks; opposite pairs are (0, 2) and (1, 3) of each list.
IRIS_RING = {"R": (469, 470, 471, 472), "L": (474, 475, 476, 477)}
#: Outer eye corners (lateral canthi) - the rigid span used for tracking.
OUTER_CORNER = {"R": 33, "L": 263}
#: Inner eye corners (medial canthi).
INNER_CORNER = {"R": 133, "L": 362}
#: Eye-aspect-ratio landmarks, order p1..p6 of Soukupova & Cech (2016):
#: p1, p4 = eye corners; (p2, p6) and (p3, p5) = upper/lower lid pairs.
EAR_POINTS = {
    "R": (33, 160, 158, 133, 153, 144),
    "L": (362, 385, 387, 263, 373, 380),
}

# --------------------------------------------------------------------------
# Frame quality gates (engineering thresholds, tune on the demo machine)
# --------------------------------------------------------------------------

#: Reject frames with |head yaw| beyond this (project brief).
MAX_HEAD_YAW_DEG: float = 20.0

#: Absolute eye-aspect-ratio floor: below this the eye is treated as closed.
#: Deliberately low: open eyes measured ~0.20 on the installed model and
#: downgaze lowers EAR further without being a blink.
EAR_BLINK_ABS: float = 0.10
#: Relative blink gate used inside a capture: EAR below this fraction of the
#: capture's own median EAR is a blink (robust to downgaze).
EAR_BLINK_REL: float = 0.70

#: Motion-blur gate: variance of the Laplacian of the face crop (resized to
#: BLUR_ROI_WIDTH px wide). Sharp test image ~900, heavily blurred ~9.
BLUR_LAPLACIAN_MIN: float = 20.0
#: Relative blur gate inside a capture (fraction of the capture's median).
BLUR_LAPLACIAN_REL: float = 0.40
BLUR_ROI_WIDTH: int = 160

#: A capture needs at least this fraction of valid frames (project brief).
MIN_VALID_FRACTION: float = 0.60
#: ... and at least this many valid frames in absolute terms.
MIN_VALID_FRAMES: int = 10

#: Default capture length and per-person calibration length.
CAPTURE_SECONDS: float = 5.0
CALIBRATION_SECONDS: float = 1.0

# --------------------------------------------------------------------------
# Paths
# --------------------------------------------------------------------------

MODEL_RELATIVE_PATH: str = "models/face_landmarker.task"
MODEL_URL: str = (
    "https://storage.googleapis.com/mediapipe-models/face_landmarker/"
    "face_landmarker/float16/1/face_landmarker.task"
)
DATA_DIR_NAME: str = "data"
CAMERA_CALIBRATION_FILE: str = "camera_calibration.json"

SCHEMA_VERSION: int = 1


def snapshot() -> dict:
    """Return the physical constants that affect results, for session JSON."""
    return {
        "IRIS_DIAMETER_MM": IRIS_DIAMETER_MM,
        "COR_BEHIND_APEX_MM": COR_BEHIND_APEX_MM,
        "VERTEX_DISTANCE_MM": VERTEX_DISTANCE_MM,
        "LENS_DISTANCE_MM": LENS_DISTANCE_MM,
        "PANTOSCOPIC_TILT_DEG": PANTOSCOPIC_TILT_DEG,
        "IRIS_PLANE_BEHIND_APEX_MM": IRIS_PLANE_BEHIND_APEX_MM,
        "CANTHUS_SETBACK_MM": CANTHUS_SETBACK_MM,
        "MAX_HEAD_YAW_DEG": MAX_HEAD_YAW_DEG,
        "MIN_VALID_FRACTION": MIN_VALID_FRACTION,
    }
