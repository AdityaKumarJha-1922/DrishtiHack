# Nayan Mitra handoff — Module 1 (measurement core)

Pre-consultation profile, **not** a diagnosis or prescription. Everything below
is what later modules (UI, lens map, report, near-point test) can rely on.

Environment: see `ENV_REPORT.md` (Python 3.10, mediapipe 1.2.3, opencv 5.0, numpy 2.2).
Run everything from the repo root with `.venv\Scripts\python.exe`.

## 1. Coordinate conventions (single source: docstring of `core/gaze.py`)

Units: millimetres and degrees. Eye keys `"R"` / `"L"` are the subject's
**anatomical** right / left (in an un-mirrored image the right eye is on the image left).

| Frame | Origin | +X | +Y | +Z |
|---|---|---|---|---|
| camera (`cam`) | pinhole | image right (un-mirrored) | image down | out of the camera, toward the subject |
| head (`head`) | not needed (rotation only) | subject's left ear | down, toward chin | backward, into the head |
| corrected head (`ref`) | — | as head, rotated so primary gaze is exactly −Z | | |

- Face-forward is **−Z** in the head frame. Both frames coincide in orientation when the subject squarely faces the camera (`head_rotation = I`).
- `head_rotation` (3×3): `v_cam = R @ v_head`.
- Pixels: `u = cx + f·X/Z`, `v = cy + f·Y/Z`; principal point assumed at the image centre, square pixels, no distortion.
- **Never flip the frame before detection.** Mirror only the displayed copy.
- Gaze: the subject fixates the camera, so `gaze_cam = −E/|E|` for an eye at `E`.
- **vertical_deg** = `atan2(g_y, −g_z)` in `ref`: **positive = eye looks down**.
- **horizontal_deg** = `atan2(−s·g_x, −g_z)`, `s=+1` left eye, `−1` right eye: **positive = toward the nose**.
- **Lens point** `(drop_mm, nasal_mm)`: gaze line from the centre of rotation intersected with the lens plane 25.5 mm in front of it; `(0, 0)` is where primary gaze crosses. **drop positive = below, nasal positive = toward the nose.** With no tilt, `drop = 25.5·tan(vertical)`, `nasal = 25.5·tan(horizontal)`.
- **Primary gaze** is one direction shared by both eyes: mid-eye point → camera during the zero-reference step. Consequence: convergence on a near target reads as a positive nasal angle for each eye (≈3.7° at 50 cm), also in the zero-reference pose itself. Vertical reads 0 there.
- Head pose vs camera (`head_pose_angles_deg`): yaw + = face toward image right (subject's left); pitch + = chin down; roll + = clockwise in the un-mirrored image.
- **distance_mm** = straight-line range camera pinhole → iris centre (mean of both eyes). `demand_D = 1000 / distance_mm`.

## 2. Constants (`core/constants.py`)

| Constant | Value | Source / assumption |
|---|---|---|
| `IRIS_DIAMETER_MM` | 11.7 | Project brief; population average, **not** the patient's. Scales every distance linearly. |
| `COR_BEHIND_APEX_MM` | 13.5 | Project brief. |
| `VERTEX_DISTANCE_MM` | 12.0 | Project brief. |
| `LENS_DISTANCE_MM` | 25.5 | 13.5 + 12.0. |
| `PANTOSCOPIC_TILT_DEG` | 0.0 | Project brief (no tilt). `lens_point_mm` supports other values. |
| `IRIS_PLANE_BEHIND_APEX_MM` | 3.0 | **Assumption** (round geometric figure). Only shifts distances by ~1 mm per mm; no effect on angles. |
| `COR_BEHIND_IRIS_MM` | 10.5 | 13.5 − 3.0. |
| `CANTHUS_SETBACK_MM` | 8.0 | **Assumption, a guess, not a clinical statistic**: outer eye corners behind the iris plane. Error only grows away from the calibration distance; replace per person with `refine_setback` (key `N` in the demo). |
| `A4_HEIGHT_MM` / `A4_WIDTH_MM` | 297 / 210 | ISO 216. |
| `MIN_FRAME_WIDTH/HEIGHT` | 1280 / 720 | Brief. |
| `MAX_HEAD_YAW_DEG` | 20 | Brief. |
| `EAR_BLINK_ABS` / `EAR_BLINK_REL` | 0.10 / 0.70 | Engineering thresholds. Open eyes read ≈0.20 on this model; the relative gate (vs the capture's own median) is what catches blinks without rejecting downgaze. |
| `BLUR_LAPLACIAN_MIN` / `_REL` | 20 / 0.40 | Engineering thresholds; sharp test image ≈900, heavily blurred ≈9. Live value is shown in the overlay ("sharpness"). |
| `MIN_VALID_FRACTION` / `MIN_VALID_FRAMES` | 0.60 / 10 | Brief / engineering. |
| `CAPTURE_SECONDS` / `CALIBRATION_SECONDS` | 5 / 1 | Brief. |
| Landmark indices | `IRIS_CENTER` R 468, L 473; `IRIS_RING` R 469–472, L 474–477 (pairs (0,2) horizontal, (1,3) vertical); `OUTER_CORNER` R 33, L 263 | Verified on the installed model. Note: `ENV_REPORT.md` labels 468–472 "Left"; that is image-left = the subject's **right** eye. |

No clinical statistics are used anywhere beyond the brief's constants.

## 3. Public API

```python
# core/camera.py
open_camera(camera_index=0, width=1280, height=720, allow_lower=False) -> (cap, w, h)   # raises CameraError
focal_from_a4(long_side_px, distance_mm) -> float                                        # px * mm / 297
detect_a4(frame_bgr) -> Optional[(long_side_px, corners[4,2])]
calibrate_focal_interactive(cap, camera_index, distance_mm, window=...) -> Optional[CameraCalibration]
make_calibration(camera_index, width, height, f_px, method="synthetic", ...) -> CameraCalibration
save_calibration(calib, path=None) -> str          # data/camera_calibration.json, key "cam0_1280x720"
load_calibration(camera_index, width, height, path=None) -> Optional[CameraCalibration]
require_matching_resolution(calib, width, height)  # raises ResolutionMismatchError

# core/landmarks.py
FaceTracker(model_path=None)                       # context manager; VIDEO mode
FaceTracker.process(frame_bgr, timestamp_ms=None) -> FaceObservation
observation_from_arrays(landmarks_px[478,2], head_rotation[3,3], (w,h), timestamp_ms=0, blur_var=None) -> FaceObservation
head_rotation_from_mp_matrix(matrix4x4) -> R[3,3]  # adapter, MediaPipe -> our frames
fit_circle(points[N,2]) -> (centre, diameter);  eye_aspect_ratio(landmarks_px, eye) -> float

# core/distance.py
pixel_rays(pixels, cam) -> unit rays (cam frame)
iris_range_mm(obs, cam, eye) -> float                                   # Stage A
fit_distance_model(observations, cam, setback_mm=8.0) -> DistanceModel  # Stage A, medians over frames
track_eyes(obs, cam, model) -> EyeTrack                                 # Stage B
refine_setback(far_observations, near_observations, cam) -> DistanceModel
demand_dioptres(distance_mm) -> float

# core/gaze.py  (pure numpy)
gaze_vector_cam(eye_position_cam) -> g_cam
cam_to_head(v_cam, R) / head_to_cam(v_head, R)
primary_gaze_from_eyes(eye_right_cam, eye_left_cam, R) -> p_head
GazeReference(primary_gaze_head)   .R_ref  -> head -> ref rotation
eye_in_head_angles_deg(gaze_head, reference, eye) -> (vertical_deg, horizontal_deg)
lens_point_mm(gaze_head, reference, eye, lens_distance_mm=25.5, pantoscopic_tilt_deg=0) -> (drop_mm, nasal_mm)
compute_eye_gaze(eye, eye_position_cam, R, reference) -> EyeGaze
head_pose_angles_deg(R) -> (yaw, pitch, roll)

# core/capture.py
calibrate_person(observations, cam, setback_mm=8.0) -> PersonCalibration   # zero-reference step
measure_frame(obs, cam, person) -> FrameMeasurement                        # .value("R_lens_drop_mm") etc.
summarise_task(name, frames, duration_s=0.0) -> TaskResult                 # pure
capture_task(name, seconds=5, *, source, tracker, cam, person, on_frame=None, clock=time.monotonic) -> TaskResult
Session(camera, person=None, tasks=[], notes={}); .add_task(t); .save(directory=None) -> path; Session.load(path)
QUANTITIES   # tuple of the stats keys below
```

`source` is anything with `read() -> (ok, frame_bgr)`; `tracker` anything with
`process(frame) -> FaceObservation`. That is how the tests run without a camera.

Typical use:

```python
cap, w, h = open_camera(0)
cam = load_calibration(0, w, h)                       # or calibrate_focal_interactive(...)
with FaceTracker() as tracker:
    person = calibrate_person([tracker.process(cap.read()[1]) for _ in range(30)], cam)
    session = Session(camera=cam, person=person)
    session.add_task(capture_task("sewing", 5, source=cap, tracker=tracker, cam=cam, person=person))
    session.save()
```

## 4. Session JSON schema (`data/session_<YYYYmmdd_HHMMSS>.json`, schema_version 1)

Strict JSON: non-finite numbers are written as `null`.

```json
{
  "schema_version": 1,
  "created": "2026-11-17T14:02:11",
  "constants": {
    "IRIS_DIAMETER_MM": 11.7, "COR_BEHIND_APEX_MM": 13.5, "VERTEX_DISTANCE_MM": 12.0,
    "LENS_DISTANCE_MM": 25.5, "PANTOSCOPIC_TILT_DEG": 0.0, "IRIS_PLANE_BEHIND_APEX_MM": 3.0,
    "CANTHUS_SETBACK_MM": 8.0, "MAX_HEAD_YAW_DEG": 20.0, "MIN_VALID_FRACTION": 0.6
  },
  "camera": {
    "camera_index": 0, "width": 1280, "height": 720, "f_px": 950.0, "cx": 639.5, "cy": 359.5,
    "method": "a4_auto", "a4_px": 705.4, "a4_distance_mm": 400.0, "created": "2026-11-17T13:58:40"
  },
  "person": {
    "distance": {
      "iris_distance_mm": 490.5,
      "span_mm": 90.0,
      "corner_vec_head": [90.0, 0.0, 0.0],
      "cor_offset_head": {"R": [-32.0, -1.0, 2.5], "L": [32.0, -1.0, 2.5]},
      "setback_mm": 8.0,
      "n_frames": 30
    },
    "gaze": {"primary_gaze_head": [0.0, 0.05, -0.9987]},
    "ear_open": 0.21,
    "created": "2026-11-17T14:01:02"
  },
  "tasks": [
    {
      "name": "sewing",
      "ok": true,
      "failure_reason": "",
      "n_frames": 148,
      "n_valid": 139,
      "valid_fraction": 0.939,
      "duration_s": 5.01,
      "rejected": {"blink": 7, "blur": 2},
      "stats": {
        "distance_mm":      {"median": 342.1, "q1": 339.8, "q3": 344.0, "iqr": 4.2},
        "demand_D":         {"median": 2.92,  "q1": 2.91,  "q3": 2.94,  "iqr": 0.03},
        "vertical_deg":     {"median": 21.4,  "q1": 20.9,  "q3": 21.8,  "iqr": 0.9},
        "R_vertical_deg":   {"median": 21.3,  "q1": 20.8,  "q3": 21.8,  "iqr": 1.0},
        "R_horizontal_deg": {"median": 5.1,   "q1": 4.8,   "q3": 5.4,   "iqr": 0.6},
        "R_lens_drop_mm":   {"median": 9.9,   "q1": 9.7,   "q3": 10.2,  "iqr": 0.5},
        "R_lens_nasal_mm":  {"median": 2.3,   "q1": 2.1,   "q3": 2.4,   "iqr": 0.3},
        "L_vertical_deg":   {"median": 21.5,  "q1": 21.0,  "q3": 21.9,  "iqr": 0.9},
        "L_horizontal_deg": {"median": 5.3,   "q1": 5.0,   "q3": 5.6,   "iqr": 0.6},
        "L_lens_drop_mm":   {"median": 10.0,  "q1": 9.8,   "q3": 10.3,  "iqr": 0.5},
        "L_lens_nasal_mm":  {"median": 2.4,   "q1": 2.2,   "q3": 2.5,   "iqr": 0.3},
        "head_yaw_deg":     {"median": 1.2,   "q1": 0.8,   "q3": 1.6,   "iqr": 0.8},
        "head_pitch_deg":   {"median": -6.0,  "q1": -6.4,  "q3": -5.5,  "iqr": 0.9},
        "head_roll_deg":    {"median": 0.4,   "q1": 0.1,   "q3": 0.7,   "iqr": 0.6}
      },
      "lens_points": {
        "R": [[2.31, 9.92], [2.28, 9.87]],
        "L": [[2.40, 10.01], [2.44, 9.95]]
      },
      "created": "2026-11-17T14:02:05"
    }
  ],
  "notes": {}
}
```

(The numbers above illustrate the format; they are not measurements.)

- `stats` keys are exactly `core.capture.QUANTITIES`; `vertical_deg` is the mean of both eyes. `stats` is `{}` when a task has no valid frame.
- `lens_points[eye]` is one `[nasal_mm, drop_mm]` pair per **valid** frame (x toward the nose, y downward) — feed directly to the heat map. For a face-on lens drawing, the right lens' nasal direction is toward screen-right, the left lens' toward screen-left.
- `ok == false` → `failure_reason` is a readable sentence, e.g. `only 25/50 frames valid (50%, need 60% and >= 10); main cause: head_yaw (25 frames)`. Rejection reasons: `face_lost`, `head_yaw`, `blink`, `blur`, `no_frame`.
- `notes` is free for later modules (near point, reading add, task labels…). Unknown keys survive a load/save round trip.
- `person` may be `null` before the zero-reference step.

## 5. How the measurement works (decisions worth knowing)

1. **Focal length** from an A4 sheet: `f_px = long_side_px × distance_mm / 297`. Stored per camera index + resolution; `measure_frame` raises `ResolutionMismatchError` if frames differ from the calibrated size.
2. **Stage A distance** uses the iris' *angular* size between the two horizontal ring landmarks: `range = 11.7 / (2·tan(angle/2))`. Same physics as `Z = f·D/px`, but exact off-axis. Horizontal pair only: lids cover the vertical one (real image: 17.0 px horizontal vs 14.9 px vertical).
3. **Stage B tracking** fits a rigid per-person model at calibration (outer-corner vector and each eye's centre of rotation, in the head frame) and afterwards solves the two corner depths so the 3D corner vector equals the stored one rotated by the current head rotation. This is the "yaw-corrected span", done for all three rotation axes.
4. **Gaze direction does not depend on depth**: it is the reversed pixel ray through the iris centre. Depth only sets the distance. Angle errors therefore come almost entirely from the head rotation.
5. **Zero reference** removes the face model's arbitrary forward axis. It assumes the head is in its natural upright posture and the camera is at eye level; any tilt at that moment becomes a constant offset in all later vertical angles.
6. **Blink / blur** gates inside a capture are relative to the capture's own medians, so steady downgaze (which lowers the eye-opening ratio) is not rejected.

## 6. Known failure modes

- **Head rotation comes from MediaPipe's transformation matrix**, which MediaPipe computes with its own assumed camera, not our calibrated `f_px`. Expect a few degrees of error, growing when the face is far from the image centre or strongly pitched. This is the main accuracy risk for the lens point (1° ≈ 0.45 mm on the lens). Not yet measured on a real camera — `tools/validate.py` drop protocol measures it.
- **Iris diameter is assumed 11.7 mm.** A person with a 12.3 mm iris reads 5 % too close at every distance. Angles are unaffected.
- **Glasses on during calibration** change the apparent iris size (lens magnification) and add reflections: calibrate with glasses off.
- **Corner setback** is a guess (8 mm). If distance error grows steadily as the person moves closer than the calibration distance, run the near-pose refinement (`N`) or tune the constant.
- **Zero reference with the camera not at eye level** or the head tilted → constant offset in vertical angle / lens drop.
- **Person not actually looking at the camera** → angles are meaningless; nothing in the pipeline can detect this.
- **Strong downgaze with lids covering the iris**: distance still works (corners), but the iris-centre landmark gets noisier.
- **A4 auto-detection** needs a white sheet against a darker background and fails when fingers cover a corner; use the manual click fallback (`M`). A sheet tilted away from the camera reads short → `f_px` too small → all distances too small.
- **Lens distortion** and off-centre principal point are ignored.
- **Mirrored input frames** silently swap eyes and break head rotation.
- **Camera resolution**: the laptop camera tops out at 1280×720; at 70 cm the iris is only ~16 px wide, so Stage A calibration is best done at ~40–50 cm.

## 7. Accuracy observed in tests

Synthetic (noise-free virtual head through a pinhole camera, `tests/`): 84 tests pass.

| Check | Result | Requirement |
|---|---|---|
| Sweep of 1 296 poses (15–70 cm, pitch −35…+15°, yaw ±18°, roll ±8°, off-centre), model axes exact | distance ≤ 0.01 %, angles < 0.0001°, lens point < 0.0001 mm | 1 %, 0.5°, 0.3 mm |
| Same sweep with the face-model axis pitched 8° from the true one | distance ≤ 0.12 %, angles and lens point unchanged | 1 %, 0.5°, 0.3 mm |
| Corner setback wrong by 7 mm, measured at 15 cm | > 2 % error with the default; < 0.2 % after `refine_setback` | — |
| 0.3 px landmark noise, medians of 60 frames at 35 cm | distance within 3 %, vertical angle within 0.5° | — |

Real camera: **not measured yet.** The real MediaPipe path was only run on a still photo (`data/sample_face.jpg`) to confirm conventions and that the pipeline executes. Run `tools/validate.py` and paste the printed statistics here.
