r"""Gaze geometry: eye-in-head angles and spectacle-lens crossing point.

==========================================================================
COORDINATE CONVENTION (the only one used in ``core``; units are millimetres)
==========================================================================

CAMERA FRAME  "cam"  (OpenCV pinhole convention)
    origin : camera pinhole
    +X     : right in the UN-MIRRORED image (increasing pixel column u)
    +Y     : down in the image             (increasing pixel row v)
    +Z     : out of the camera, into the scene (optical axis)
    pixel  : u = cx + f_px * X / Z ,  v = cy + f_px * Y / Z

HEAD FRAME  "head"  (rigidly attached to the skull; the spectacle lens
                     moves with this frame)
    +X     : toward the subject's LEFT ear
    +Y     : down, toward the chin
    +Z     : backward, from the face into the head
    so the face looks along -Z ("FORWARD" = (0, 0, -1)).

    The two frames have the same handedness and COINCIDE IN ORIENTATION when
    the subject squarely faces the camera:  head_rotation = identity.

        subject seen from the camera (un-mirrored image):

                 image left                 image right
              +--------------------------------------------+
              |             _______________                |
              |            /               \               |
              |           |   (R)     (L)   |              |      o-----> +X  (cam and head)
              |           |    subject's    |              |      |
              |           |  right    left  |              |      |
              |            \      ___      /               |      v  +Y  (cam and head)
              |             \_____________/                |
              +--------------------------------------------+
              +Z cam  : from the camera into the screen/page (toward the subject)
              +Z head : from the face into the head (same direction when frontal)

    side view (subject facing the camera):

            camera  [o]- - - - - - - - - - - - - - - (eye)  head
                     ---> +Z cam                 FORWARD <---   ---> +Z head

HEAD ROTATION  R_head  (3x3):   v_cam = R_head @ v_head ,  v_head = R_head.T @ v_cam

CORRECTED HEAD FRAME  "ref"
    MediaPipe's face-model axes are not exactly the anatomical ones (its
    "forward" is offset by a few degrees and differs per face). The
    zero-reference calibration records the head-frame direction of gaze when
    the subject looks straight ahead ("primary gaze", unit vector p_head).
    R_ref is the smallest rotation with  R_ref @ p_head = FORWARD, and
    v_ref = R_ref @ v_head. All reported angles and lens points are computed
    in this frame, i.e. relative to primary gaze.

GAZE
    The subject fixates the camera, so for an eye at position E_cam the gaze
    direction is  g_cam = normalise(camera_origin - E_cam) = -E_cam / |E_cam|.

REPORTED ANGLES (degrees, per eye, in the "ref" frame, g = unit gaze vector)
    vertical_deg   = atan2( g_y, -g_z)          positive = eye looks DOWN
    horizontal_deg = atan2(-s * g_x, -g_z)      positive = eye looks toward the NOSE
        s = +1 for the subject's left eye  (it sits at +X, nose is toward -X)
        s = -1 for the subject's right eye (it sits at -X, nose is toward +X)
    These are tangent-plane angles: tan(angle) is the gaze slope in the
    vertical / horizontal plane, which is exactly what maps to lens position.

LENS POINT (mm, per eye)
    Lens plane: LENS_DISTANCE_MM in front of the eye's centre of rotation,
    perpendicular to primary gaze (optionally tilted, see lens_point_mm).
    The primary-gaze line crosses it at the reference point (0, 0). For gaze g
    from the centre of rotation the crossing point is reported as
        drop_mm  : positive = below the reference point
        nasal_mm : positive = toward the nose
    With no tilt:  drop = L * tan(vertical),  nasal = L * tan(horizontal).

This module is pure numpy and has no dependency on MediaPipe or OpenCV.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Tuple

import numpy as np

from . import constants as C

#: Face-forward direction in the head frame and in the "ref" frame.
FORWARD = np.array([0.0, 0.0, -1.0])

#: Sign of the head-frame X coordinate of each eye (see convention above).
EYE_SIDE = {"L": 1.0, "R": -1.0}


def normalise(v: np.ndarray) -> np.ndarray:
    """Unit vector(s) along ``v`` ((3,) or (N, 3)). Frame: unchanged."""
    v = np.asarray(v, dtype=float)
    n = np.linalg.norm(v, axis=-1, keepdims=True)
    if np.any(n < 1e-12):
        raise ValueError("cannot normalise a zero-length vector")
    return v / n


def rotation_between(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """Smallest rotation matrix Q with ``Q @ a_hat = b_hat`` (Rodrigues).

    Frame: ``a`` and ``b`` are in the same frame; Q acts within that frame.
    """
    a, b = normalise(a), normalise(b)
    v = np.cross(a, b)
    c = float(np.dot(a, b))
    if c < -1.0 + 1e-12:  # opposite vectors: rotate 180 deg about any normal
        axis = normalise(np.cross(a, [1.0, 0.0, 0.0] if abs(a[0]) < 0.9 else [0.0, 1.0, 0.0]))
        return 2.0 * np.outer(axis, axis) - np.eye(3)
    K = np.array([[0.0, -v[2], v[1]], [v[2], 0.0, -v[0]], [-v[1], v[0], 0.0]])
    return np.eye(3) + K + K @ K / (1.0 + c)


def head_pose_angles_deg(head_rotation: np.ndarray) -> Tuple[float, float, float]:
    """Head yaw / pitch / roll relative to the CAMERA axes, in degrees.

    Args:
        head_rotation: (3, 3) head -> cam rotation.

    Returns:
        yaw   : positive = face turned toward camera +X (image right,
                the subject's own left).
        pitch : positive = face pointing downward (chin toward the chest).
        roll  : positive = head tilted clockwise in the un-mirrored image
                (subject's left ear toward their left shoulder).
        All are zero when the subject squarely faces the camera.
    """
    R = np.asarray(head_rotation, dtype=float)
    f = R @ FORWARD  # face direction, cam frame
    yaw = np.degrees(np.arctan2(f[0], -f[2]))
    pitch = np.degrees(np.arctan2(f[1], np.hypot(f[0], f[2])))
    roll = np.degrees(np.arctan2(R[1, 0], R[0, 0]))
    return float(yaw), float(pitch), float(roll)


def gaze_vector_cam(eye_position_cam: np.ndarray) -> np.ndarray:
    """Unit gaze vector of an eye that fixates the camera.

    Args:
        eye_position_cam: (3,) eye position, cam frame, mm.

    Returns:
        (3,) unit vector from the eye toward the camera origin, cam frame.
    """
    return normalise(-np.asarray(eye_position_cam, dtype=float))


def cam_to_head(v_cam: np.ndarray, head_rotation: np.ndarray) -> np.ndarray:
    """Rotate a direction from the cam frame into the head frame."""
    return np.asarray(head_rotation, dtype=float).T @ np.asarray(v_cam, dtype=float)


def head_to_cam(v_head: np.ndarray, head_rotation: np.ndarray) -> np.ndarray:
    """Rotate a direction from the head frame into the cam frame."""
    return np.asarray(head_rotation, dtype=float) @ np.asarray(v_head, dtype=float)


def centre_of_rotation_cam(
    eye_position_cam: np.ndarray,
    cor_behind_iris_mm: float = C.COR_BEHIND_IRIS_MM,
) -> np.ndarray:
    """Eye centre of rotation, cam frame, mm.

    ``eye_position_cam`` is the observed iris centre. While the eye fixates
    the camera, iris centre, centre of rotation and camera are collinear, so
    the CoR is ``cor_behind_iris_mm`` further along the camera ray.
    (CoR = 13.5 mm behind the corneal apex; iris plane assumed 3 mm behind it.)
    """
    e = np.asarray(eye_position_cam, dtype=float)
    return e - cor_behind_iris_mm * gaze_vector_cam(e)


@dataclass
class GazeReference:
    """Zero reference: primary (straight-ahead) gaze direction.

    Attributes:
        primary_gaze_head: (3,) unit vector, HEAD frame. Shared by both eyes:
            it is the direction from the mid-point between the eyes to the
            camera during the zero-reference frame, i.e. the direction the
            eyes would take looking straight ahead at a far target. Each
            eye's convergence onto a near target therefore shows up as a
            positive (nasal) horizontal angle, as it should on the lens.
    """

    primary_gaze_head: np.ndarray

    def __post_init__(self) -> None:
        self.primary_gaze_head = normalise(np.asarray(self.primary_gaze_head, dtype=float))

    @property
    def R_ref(self) -> np.ndarray:
        """(3, 3) rotation head frame -> "ref" frame (primary gaze -> FORWARD)."""
        return rotation_between(self.primary_gaze_head, FORWARD)

    def to_dict(self) -> dict:
        return {"primary_gaze_head": [float(x) for x in self.primary_gaze_head]}

    @classmethod
    def from_dict(cls, d: dict) -> "GazeReference":
        return cls(np.array(d["primary_gaze_head"], dtype=float))


def primary_gaze_from_eyes(
    eye_right_cam: np.ndarray,
    eye_left_cam: np.ndarray,
    head_rotation: np.ndarray,
) -> np.ndarray:
    """Primary-gaze direction from one zero-reference frame.

    Precondition: camera at eye level, subject looking straight ahead at it.

    Args:
        eye_right_cam, eye_left_cam: (3,) eye positions, cam frame, mm.
        head_rotation: (3, 3) head -> cam rotation of the same frame.

    Returns:
        (3,) unit vector, HEAD frame: direction from the mid-point between
        the eyes to the camera.
    """
    mid = 0.5 * (np.asarray(eye_right_cam, dtype=float) + np.asarray(eye_left_cam, dtype=float))
    return cam_to_head(gaze_vector_cam(mid), head_rotation)


def gaze_in_ref_frame(gaze_head: np.ndarray, reference: GazeReference) -> np.ndarray:
    """Rotate a head-frame gaze vector into the "ref" frame (unit vector)."""
    return reference.R_ref @ normalise(gaze_head)


def eye_in_head_angles_deg(
    gaze_head: np.ndarray, reference: GazeReference, eye: str
) -> Tuple[float, float]:
    """Eye-in-head angles relative to primary gaze.

    Args:
        gaze_head: (3,) gaze vector, HEAD frame.
        reference: zero reference.
        eye: "R" or "L" (subject's anatomical side).

    Returns:
        (vertical_deg, horizontal_deg): positive = down, positive = toward nose.
    """
    g = gaze_in_ref_frame(gaze_head, reference)
    vertical = np.degrees(np.arctan2(g[1], -g[2]))
    horizontal = np.degrees(np.arctan2(-EYE_SIDE[eye] * g[0], -g[2]))
    return float(vertical), float(horizontal)


def lens_point_mm(
    gaze_head: np.ndarray,
    reference: GazeReference,
    eye: str,
    lens_distance_mm: float = C.LENS_DISTANCE_MM,
    pantoscopic_tilt_deg: float = C.PANTOSCOPIC_TILT_DEG,
) -> Tuple[float, float]:
    """Where the gaze line crosses the spectacle-lens plane.

    Geometry, all in the "ref" frame with the eye's centre of rotation at the
    origin: the primary-gaze line hits the lens at P0 = L * FORWARD. The lens
    plane contains P0, the X axis, and the in-plane "down" direction
    d = (0, cos t, sin t) where t is the pantoscopic tilt (lens bottom closer
    to the cheek for t > 0; t = 0 gives a plane perpendicular to primary gaze).
    The gaze ray s * g (s > 0) is intersected with that plane.

    Args:
        gaze_head: (3,) gaze vector, HEAD frame.
        reference: zero reference.
        eye: "R" or "L".
        lens_distance_mm: CoR-to-lens distance along primary gaze.
        pantoscopic_tilt_deg: lens tilt about the X axis.

    Returns:
        (drop_mm, nasal_mm) relative to the primary-gaze crossing point;
        positive = below, positive = toward the nose. (nan, nan) if the gaze
        is parallel to or points away from the lens plane.
    """
    g = gaze_in_ref_frame(gaze_head, reference)
    t = np.radians(pantoscopic_tilt_deg)
    down = np.array([0.0, np.cos(t), np.sin(t)])      # in-plane, toward lens bottom
    normal = np.array([0.0, np.sin(t), -np.cos(t)])   # plane normal, away from the eye
    p0 = lens_distance_mm * FORWARD
    denom = float(normal @ g)
    if denom <= 1e-6:
        return float("nan"), float("nan")
    hit = (float(normal @ p0) / denom) * g
    rel = hit - p0
    return float(rel @ down), float(-EYE_SIDE[eye] * rel[0])


@dataclass
class EyeGaze:
    """Per-eye result of one frame.

    Attributes:
        eye: "R" or "L".
        eye_position_cam: (3,) observed iris centre, cam frame, mm.
        cor_cam: (3,) centre of rotation, cam frame, mm.
        gaze_cam: (3,) unit gaze vector, cam frame ("gaze in space").
        gaze_head: (3,) unit gaze vector, head frame.
        vertical_deg / horizontal_deg: eye-in-head angles (down+, nasal+).
        lens_drop_mm / lens_nasal_mm: lens crossing point (below+, nasal+).
    """

    eye: str
    eye_position_cam: np.ndarray
    cor_cam: np.ndarray
    gaze_cam: np.ndarray
    gaze_head: np.ndarray
    vertical_deg: float
    horizontal_deg: float
    lens_drop_mm: float
    lens_nasal_mm: float


def compute_eye_gaze(
    eye: str,
    eye_position_cam: np.ndarray,
    head_rotation: np.ndarray,
    reference: GazeReference,
    lens_distance_mm: float = C.LENS_DISTANCE_MM,
    pantoscopic_tilt_deg: float = C.PANTOSCOPIC_TILT_DEG,
) -> EyeGaze:
    """Full per-eye chain: eye position (cam) -> angles and lens point.

    Args:
        eye: "R" or "L".
        eye_position_cam: (3,) iris centre, cam frame, mm.
        head_rotation: (3, 3) head -> cam.
        reference: zero reference (primary gaze, head frame).
    """
    e = np.asarray(eye_position_cam, dtype=float)
    g_cam = gaze_vector_cam(e)
    g_head = cam_to_head(g_cam, head_rotation)
    vertical, horizontal = eye_in_head_angles_deg(g_head, reference, eye)
    drop, nasal = lens_point_mm(g_head, reference, eye, lens_distance_mm, pantoscopic_tilt_deg)
    return EyeGaze(
        eye=eye,
        eye_position_cam=e,
        cor_cam=centre_of_rotation_cam(e),
        gaze_cam=g_cam,
        gaze_head=g_head,
        vertical_deg=vertical,
        horizontal_deg=horizontal,
        lens_drop_mm=drop,
        lens_nasal_mm=nasal,
    )
