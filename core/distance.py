"""Working distance and 3D eye positions.

All positions are in the CAMERA frame defined in core/gaze.py (mm).
"Distance" always means the straight-line range from the camera pinhole to
the observed iris centre (about 3 mm behind the corneal apex), not the depth
Z along the optical axis.

Stage A - per-person calibration (glasses off, looking at the camera)
    Range from the iris: an iris of diameter D that faces the camera subtends
    the angle a between the rays through its two horizontal edge landmarks, so

        range = D / (2 * tan(a / 2))

    This is the pinhole relation Z = f_px * D / d_px written with angles; it
    stays exact when the face is away from the image centre, where the
    plain pixel formula over-reads the diameter.

Stage B - tracking (works when lids cover the iris, e.g. in downgaze)
    Stage A fixes a small rigid model of THIS person in the head frame:
      * the vector between the two outer eye corners (the "span", ~8x wider
        in pixels than the iris), and
      * each eye's centre of rotation relative to the corner mid-point.
    Later frames solve for the two corner depths such that the 3D corner
    vector equals the stored one rotated by the current head rotation. That
    handles head yaw (and pitch/roll) exactly instead of with a cos(yaw) fix.

    One number cannot be observed from a single calibration pose: how far the
    corners sit BEHIND the iris plane (``setback_mm``). It defaults to the
    documented assumption CANTHUS_SETBACK_MM and can be measured per person
    with ``refine_setback`` from a second, closer pose.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence

import numpy as np

from . import constants as C
from .camera import CameraCalibration, require_matching_resolution
from .landmarks import EYES, FaceObservation


def pixel_rays(pixels: np.ndarray, cam: CameraCalibration) -> np.ndarray:
    """Unit viewing rays for pixel coordinates.

    Args:
        pixels: (2,) or (N, 2) pixel coordinates (u, v).
        cam: pinhole intrinsics.

    Returns:
        (3,) or (N, 3) unit vectors in the cam frame, pointing into the scene.
    """
    p = np.asarray(pixels, dtype=float)
    rays = np.stack(
        [(p[..., 0] - cam.cx) / cam.f_px, (p[..., 1] - cam.cy) / cam.f_px, np.ones(p.shape[:-1])],
        axis=-1,
    )
    return rays / np.linalg.norm(rays, axis=-1, keepdims=True)


def pinhole_depth_mm(f_px: float, real_size_mm: float, size_px: float) -> float:
    """Textbook pinhole depth ``Z = f_px * real_size_mm / size_px``."""
    return float(f_px) * float(real_size_mm) / float(size_px)


def iris_range_mm(
    obs: FaceObservation,
    cam: CameraCalibration,
    eye: str,
    iris_diameter_mm: float = C.IRIS_DIAMETER_MM,
) -> float:
    """Stage A: camera-to-iris-centre range from the iris' angular size.

    Uses the horizontal ring pair: the 11.7 mm figure is a horizontal
    diameter, and lids hide the top/bottom of the iris.

    Precondition: the eye looks at the camera (iris disc faces the camera).
    """
    ring = obs.iris_ring_px[eye]
    r0, r2 = pixel_rays(ring[[0, 2]], cam)
    half_angle = 0.5 * np.arccos(np.clip(float(r0 @ r2), -1.0, 1.0))
    if half_angle <= 0.0:
        return float("nan")
    return float(iris_diameter_mm / (2.0 * np.tan(half_angle)))


@dataclass
class DistanceModel:
    """Per-person rigid model from Stage A (all vectors in the HEAD frame, mm).

    Attributes:
        iris_distance_mm: Stage A distance (median over frames of the mean of
            both eyes), camera to iris centre.
        corner_vec_head: (3,) vector from the right to the left outer eye corner.
        cor_offset_head: eye -> (3,) centre of rotation minus corner mid-point.
        setback_mm: assumed/refined depth of the corners behind the iris plane.
        n_frames: number of frames the model was fitted on.
    """

    iris_distance_mm: float
    corner_vec_head: np.ndarray
    cor_offset_head: Dict[str, np.ndarray]
    setback_mm: float = C.CANTHUS_SETBACK_MM
    n_frames: int = 0

    @property
    def span_mm(self) -> float:
        """This person's outer-corner to outer-corner span."""
        return float(np.linalg.norm(self.corner_vec_head))

    def to_dict(self) -> dict:
        return {
            "iris_distance_mm": float(self.iris_distance_mm),
            "span_mm": self.span_mm,
            "corner_vec_head": [float(x) for x in self.corner_vec_head],
            "cor_offset_head": {e: [float(x) for x in v] for e, v in self.cor_offset_head.items()},
            "setback_mm": float(self.setback_mm),
            "n_frames": int(self.n_frames),
        }

    @classmethod
    def from_dict(cls, d: dict) -> "DistanceModel":
        return cls(
            iris_distance_mm=float(d["iris_distance_mm"]),
            corner_vec_head=np.array(d["corner_vec_head"], dtype=float),
            cor_offset_head={e: np.array(v, dtype=float) for e, v in d["cor_offset_head"].items()},
            setback_mm=float(d["setback_mm"]),
            n_frames=int(d.get("n_frames", 0)),
        )


@dataclass
class EyeTrack:
    """Stage B output for one frame (cam frame, mm).

    Attributes:
        eye_position_cam: eye -> (3,) iris centre: the iris-centre pixel
            back-projected to the tracked range.
        cor_cam: eye -> (3,) centre of rotation from the rigid model.
        range_mm: eye -> camera-to-iris-centre range.
        distance_mm: mean of both eyes' ranges (the working distance).
        corner_mid_cam: (3,) mid-point of the outer eye corners.
    """

    eye_position_cam: Dict[str, np.ndarray] = field(default_factory=dict)
    cor_cam: Dict[str, np.ndarray] = field(default_factory=dict)
    range_mm: Dict[str, float] = field(default_factory=dict)
    distance_mm: float = float("nan")
    corner_mid_cam: Optional[np.ndarray] = None


def _corner_rays(obs: FaceObservation, cam: CameraCalibration):
    """Unit rays (cam frame) through the right and left outer eye corners."""
    lm = obs.landmarks_px
    return pixel_rays(lm[[C.OUTER_CORNER["R"], C.OUTER_CORNER["L"]]], cam)


def _frame_model(obs: FaceObservation, cam: CameraCalibration, setback_mm: float):
    """Stage A on a single frame -> (iris_distance, corner_vec, cor_R, cor_L)."""
    R = obs.head_rotation
    iris_pos, cor = {}, {}
    for eye in EYES:
        ray = pixel_rays(obs.iris_center_px[eye], cam)
        rng = iris_range_mm(obs, cam, eye)
        iris_pos[eye] = rng * ray
        cor[eye] = (rng + C.COR_BEHIND_IRIS_MM) * ray  # collinear while fixating the camera
    # Head-frame depth (+Z = into the head) of the iris plane, then the corners.
    z_iris = 0.5 * ((R.T @ iris_pos["R"])[2] + (R.T @ iris_pos["L"])[2])
    ray_r, ray_l = _corner_rays(obs, cam)
    corner_r = (z_iris + setback_mm) / (R.T @ ray_r)[2] * ray_r
    corner_l = (z_iris + setback_mm) / (R.T @ ray_l)[2] * ray_l
    mid = 0.5 * (corner_r + corner_l)
    distance = 0.5 * (np.linalg.norm(iris_pos["R"]) + np.linalg.norm(iris_pos["L"]))
    return (
        distance,
        R.T @ (corner_l - corner_r),
        R.T @ (cor["R"] - mid),
        R.T @ (cor["L"] - mid),
    )


def fit_distance_model(
    observations: Iterable[FaceObservation],
    cam: CameraCalibration,
    setback_mm: float = C.CANTHUS_SETBACK_MM,
) -> DistanceModel:
    """Stage A: fit the per-person model from ~1 s of straight-ahead frames.

    Preconditions: glasses off, both eyes looking at the camera, iris fully
    visible. Frames whose ``quality.ok`` is False are ignored. Every model
    component is the median over the remaining frames.

    Raises:
        ValueError: no usable frame.
        ResolutionMismatchError: frames do not match the camera calibration.
    """
    good: List[FaceObservation] = [o for o in observations if o.found and o.quality.ok]
    if not good:
        raise ValueError("no valid frames for person calibration")
    require_matching_resolution(cam, *good[0].image_size)
    rows = [_frame_model(o, cam, setback_mm) for o in good]
    dist = float(np.median([r[0] for r in rows]))
    if not np.isfinite(dist) or dist <= 0:
        raise ValueError("iris size could not be measured; is the iris visible?")
    return DistanceModel(
        iris_distance_mm=dist,
        corner_vec_head=np.median(np.array([r[1] for r in rows]), axis=0),
        cor_offset_head={
            "R": np.median(np.array([r[2] for r in rows]), axis=0),
            "L": np.median(np.array([r[3] for r in rows]), axis=0),
        },
        setback_mm=float(setback_mm),
        n_frames=len(good),
    )


def track_eyes(obs: FaceObservation, cam: CameraCalibration, model: DistanceModel) -> EyeTrack:
    """Stage B: distance and 3D eye positions for one frame.

    Solves, in the least-squares sense, for the corner depths (dL, dR):

        dL * ray_L - dR * ray_R = R_head @ corner_vec_head        (cam frame)

    then places each centre of rotation with the rigid model. The eye
    fixates the camera, so its iris centre lies on the camera ray
    COR_BEHIND_IRIS_MM in front of the CoR; the reported eye position is the
    iris-centre pixel back-projected to that range.

    Precondition: ``obs.found``. Requires the frame size of the calibration.
    """
    require_matching_resolution(cam, *obs.image_size)
    R = obs.head_rotation
    ray_r, ray_l = _corner_rays(obs, cam)
    A = np.column_stack([ray_l, -ray_r])
    (d_l, d_r), *_ = np.linalg.lstsq(A, R @ model.corner_vec_head, rcond=None)
    mid = 0.5 * (d_l * ray_l + d_r * ray_r)
    out = EyeTrack(corner_mid_cam=mid)
    for eye in EYES:
        cor = mid + R @ model.cor_offset_head[eye]
        rng = float(np.linalg.norm(cor) - C.COR_BEHIND_IRIS_MM)
        out.cor_cam[eye] = cor
        out.range_mm[eye] = rng
        out.eye_position_cam[eye] = rng * pixel_rays(obs.iris_center_px[eye], cam)
    out.distance_mm = 0.5 * (out.range_mm["R"] + out.range_mm["L"])
    return out


def demand_dioptres(distance_mm: float) -> float:
    """Focusing demand in dioptres: 1000 / distance_mm (= 100 / distance_cm)."""
    return 1000.0 / distance_mm if distance_mm and distance_mm > 0 else float("nan")


def refine_setback(
    far_observations: Sequence[FaceObservation],
    near_observations: Sequence[FaceObservation],
    cam: CameraCalibration,
    bounds_mm=(-10.0, 40.0),
) -> DistanceModel:
    """Optional: measure this person's corner setback from a second pose.

    ``far_observations`` are the normal Stage A frames (~50 cm);
    ``near_observations`` are frames at a clearly different distance (e.g.
    ~25 cm), again glasses off and looking at the camera. The setback is
    chosen so that the tracked (span) distance at the near pose equals the
    iris distance measured there.

    Returns:
        A model fitted on the far frames with the refined setback. If no
        consistent solution exists inside ``bounds_mm`` the default-assumption
        model is returned unchanged.
    """
    from scipy.optimize import brentq

    near = [o for o in near_observations if o.found and o.quality.ok]
    if not near:
        raise ValueError("no valid near frames for setback refinement")
    iris_near = float(np.median(
        [0.5 * (iris_range_mm(o, cam, "R") + iris_range_mm(o, cam, "L")) for o in near]
    ))

    def mismatch(setback: float) -> float:
        model = fit_distance_model(far_observations, cam, setback)
        return float(np.median([track_eyes(o, cam, model).distance_mm for o in near])) - iris_near

    lo, hi = bounds_mm
    if mismatch(lo) * mismatch(hi) > 0:
        return fit_distance_model(far_observations, cam)
    return fit_distance_model(far_observations, cam, brentq(mismatch, lo, hi, xtol=1e-3))
