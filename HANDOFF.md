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

Update: the A4 step, zero-reference step and live demo were reported working on the project webcam; no accuracy numbers were recorded.

---

# Focus tests — near point, far point, tentative add (`core/focus_tests.py`)

Built on the Module 1 API only (`measure_frame`, `Session.notes`); no Module 1 file was changed.
**Not a prescription.** Every add carries the label `tentative, for professional confirmation`.

## 8. Protocol and formulas

- **Near point**: fine-text target beside the camera; camera moves closer until the text blurs; stop signal. **Far point**: same, moving away.
- Three usable trials per test. The stop distance is the median tracked distance over the 0.5 s before the signal.
- Reported per test: median and spread (max − min) in cm and in dioptres (`D = 100 / cm`, computed per trial).
- **Near point beyond 65 cm** in at least half of the trials (or the patient pressing "no end point") → status `beyond_arms_length`, no number reported.
- **Far point**: blur before 70 cm in the majority of trials → `likely_short_sight = true` with the far-point dioptres. A far trial ends by itself when the tracked distance reaches 70 cm (`clear_to_limit`).
- `amplitude_D = near_point_D − far_point_D`
- `add_D = demand_D − (far_point_D + amplitude_D / 2)`, clipped to 0 … +3.50, rounded to the nearest 0.25 D (exact halves round up). `demand_D` is the task's median from Module 1.

Assumptions and special cases (all visible in the JSON):

| Case | What is used | Flag |
|---|---|---|
| Text still clear at 70 cm | `far_point_D = 0` (far point treated as distant). **Assumption**: this test cannot detect long sight. | `far_point.is_bound = true` |
| Near point beyond arm's length | `near_point_D = 1000/650 = 1.54 D` as an upper bound, so the amplitude is an upper bound and the add is a **minimum** | `amplitude_is_upper_bound`, `task_adds[].add_is_minimum` |
| Near point not closer than far point | no amplitude, no add | `add_D = null`, `note` says to repeat |
| Raw add above +3.50 | clipped | `note: "limited to +3.50 D"`, `raw_add_D` keeps the unclipped value |
| Task further than the far point (short sight) | add clips to 0 | `note` says it is distance blur |
| One test missing | no add | `note` |

Constants (in `core/focus_tests.py`): `NEAR_LIMIT_MM = 650`, `FAR_LIMIT_MM = 700`, `ADD_MAX_D = 3.50`, `ADD_STEP_D = 0.25`, `N_TRIALS = 3` (all from the brief); `STOP_WINDOW_S = 0.5`, `TRIAL_TIMEOUT_S = 45` (engineering).

## 9. Stop signal

- `KeyStopSignal` — spacebar, always available.
- `VoskStopSignal` — offline keyword spotting, English "stop" and Hindi "ruko" (`रुको`, also `रुक`, `रुकिए`). Optional: `VoskStopSignal.create()` returns `(None, reason)` if the `vosk` package, a model folder or the microphone is missing, and the tests then run on the spacebar alone.
- Installed on the project laptop: `vosk==0.3.45` (in `requirements.txt`), `models/vosk-en/` (vosk-model-small-en-us-0.15) and `models/vosk-hi/` (vosk-model-small-hi-0.22). Both model folders are gitignored (~85 MB); on a fresh checkout unzip them again from https://alphacephei.com/vosk/models so that `models/vosk-en/am/` exists. Either folder alone also works.
- Each model runs a **full-vocabulary** recogniser and a stop is a stop word in the running transcript. A recogniser restricted to the stop words was rejected: it turned "step a bit closer" into "stop".
- What was checked (synthesized English speech, two Windows voices, fed through `VoskStopSignal` at real-time pace):
  - 9 phrases without a stop word: no trigger. 8 phrases containing "stop": all triggered, within about 1 s of the word.
  - The Hindi model's vocabulary contains `रुको`, `रुक`, `रुकिए`. It also writes English "stop" as `स्टॉप` (counted as a stop word), but caught it in only 1 of 8 clips, so keep the English model for "stop".
  - The live microphone stream opens at 16 kHz and stays silent in a quiet second.
  - Decoding both models costs about 0.5 s of CPU per second of audio; queued audio was seen to back up briefly (up to ~2 s). The patient should **hold still, then speak** — the stop distance is whatever the tracker reads when the word is recognised.
- **Not checked: a real voice, and "ruko" in particular** (no Hindi speech was available to test with). Try both words at the microphone before relying on voice in the demo; the spacebar always works.

## 10. Public API

```python
# pure
dioptres(distance_mm) -> float
amplitude_dioptres(near_point_D, far_point_D) -> float          # nan if not positive
raw_add(demand_D, far_point_D, amplitude_D) -> float
tentative_add(demand_D, far_point_D, amplitude_D) -> float      # clipped 0..3.50, 0.25 steps
summarise_near_point(trials) -> PointResult
summarise_far_point(trials) -> PointResult
task_add(task_name, demand_D, near, far) -> TaskAdd
build_focus_profile(near_trials, far_trials, tasks=()) -> FocusProfile   # adds for every ok task
write_to_session(session, profile);  read_from_session(session) -> Optional[FocusProfile]
find_stop_word(text) -> Optional[str]

# running a trial (camera-agnostic, like capture_task)
run_point_trial(kind, *, source, tracker, cam, person, stop, on_frame=None,
                clock=time.monotonic, timeout_s=45) -> PointTrial
#   kind: "near" | "far";  stop: object with arm() and poll() -> Optional[str]
#   on_frame(frame, obs, measurement, distance_mm, elapsed_s) may return "limit" or "abort"
KeyStopSignal(); VoskStopSignal.create(models_dir=None) -> (signal | None, status); CombinedStopSignal(*signals)
```

`PointTrial.outcome`: `stop` (blur signalled), `limit` (no end point), or unusable: `aborted`, `timeout`, `no_measurement`.

## 11. Session JSON extension — `notes["focus_tests"]`

Module 1's schema is unchanged (`schema_version` stays 1); the block lives in the free-form `notes`. Non-finite values are `null`.

```json
"notes": {
  "focus_tests": {
    "schema_version": 1,
    "label": "tentative, for professional confirmation",
    "created": "2026-11-17T15:20:44",
    "limits": {"near_limit_cm": 65.0, "far_limit_cm": 70.0, "add_max_D": 3.5, "add_step_D": 0.25},
    "near_point": {
      "kind": "near",
      "status": "measured",
      "trials": [
        {"outcome": "stop", "distance_cm": 38.0, "signal": "key"},
        {"outcome": "stop", "distance_cm": 40.0, "signal": "voice:stop"},
        {"outcome": "stop", "distance_cm": 44.0, "signal": "key"}
      ],
      "median_cm": 40.0, "spread_cm": 6.0, "median_D": 2.5, "spread_D": 0.359,
      "point_D": 2.5, "is_bound": false, "likely_short_sight": false,
      "message": "Near point: 40.0 cm (spread 6.0 cm) = 2.50 D (spread 0.36 D), 3 trials"
    },
    "far_point": {
      "kind": "far",
      "status": "clear_to_limit",
      "trials": [
        {"outcome": "limit", "distance_cm": 70.0, "signal": "auto"},
        {"outcome": "limit", "distance_cm": 70.0, "signal": "auto"},
        {"outcome": "limit", "distance_cm": 70.0, "signal": "auto"}
      ],
      "median_cm": null, "spread_cm": null, "median_D": null, "spread_D": null,
      "point_D": 0.0, "is_bound": true, "likely_short_sight": false,
      "message": "Far point: text stayed clear out to 70 cm (no sign of short sight here)"
    },
    "amplitude_D": 2.5,
    "amplitude_is_upper_bound": false,
    "task_adds": [
      {"task": "sewing", "demand_D": 3.0, "add_D": 1.75, "raw_add_D": 1.75,
       "add_is_minimum": false, "note": "", "label": "tentative, for professional confirmation"},
      {"task": "reading", "demand_D": 2.5, "add_D": 1.25, "raw_add_D": 1.25,
       "add_is_minimum": false, "note": "", "label": "tentative, for professional confirmation"}
    ]
  }
}
```

(Illustrative numbers, not measurements.)

- `near_point.status`: `measured` | `beyond_arms_length` | `not_done`. `far_point.status`: `blur_before_limit` | `clear_to_limit` | `not_done`.
- `point_D` is the value that went into the formula; `is_bound` says it is a limit, not a measurement.
- `task_adds` has one entry per task with `ok == true`; `add_D` is `null` when it could not be computed (`note` says why). For the SMS card use `TaskAdd.describe()` or `FocusProfile.summary_lines()`.
- `tools/focus_demo.py` loads the newest `data/session_*.json`, runs both tests and saves a **new** session file containing the block (the original file is left untouched).

## 12. Known limits of the focus tests

- The blur end point is the patient's own judgement; trial spread is reported so the reader can judge it.
- Distance at the stop signal lags the true moment by reaction time (and speech-recognition delay for voice); moving slowly keeps this small. Not measured.
- The far test only covers out to 70 cm, so mild short sight (far point beyond 70 cm) and any long sight are invisible to it.
- With the far point taken as 0 D when the text stays clear, the add is relative to the patient's uncorrected distance vision. Do the near test without reading glasses.
- Very close to the camera the face can leave the frame; the trial then reports `no_measurement` and is repeated.
- Tested without a patient only: 34 tests in `tests/test_focus_tests.py` cover the add formula, summaries and trial logic (synthetic head moving toward/away from the camera). `tools/focus_demo.py` was run headless on a still photo with scripted key presses. Voice spotting was exercised on synthesized speech (section 9). No full trial has been run with a live camera yet.

---

# Report — lens map, dioptre strip, card, SMS (`core/report.py`)

Reads a Session (object, dict or JSON path) including `notes["focus_tests"]`; changes nothing in it. Every PNG carries the footer **"Pre-consultation profile. Not a prescription."** (`report.FOOTER`).

```bash
.venv\Scripts\python.exe tools\session_card.py                      # newest data/session_*.json
.venv\Scripts\python.exe tools\session_card.py data\session_X.json --lens-width 50 --lens-height 30 --bridge 18 --fitting-height 18
```

Writes `<session>_lens_map.png`, `_strip.png`, `_card.png` (all 1200 px wide) and `_sms.txt` next to the session. Rendered examples from a synthetic session: `data/sample_report/` (gitignored with the rest of `data/`).

## 13. Drawings

- **Lens map** — front view as the optometrist faces the wearer: the wearer's **right lens on the picture left**. Picture mm, x right, y up, pupils at y = 0. Right lens: `x = pupil_x + nasal`; left lens: `x = pupil_x − nasal`; both: `y = −drop`. Cross = primary-gaze pupil (lens point 0, 0). Each OK task is a translucent zone from its per-frame `lens_points`: Gaussian-smoothed density (σ = 0.8 mm, display only), outer contour holds 90 % of frames, core 50 %. Direct labels in a column beside each lens with leader lines; 10 mm scale bar.
- **Dioptre strip** — x axis in dioptres with a cm scale on top. Band from far-point D to near-point D = clear range; its first half (darker) = comfortable half, the part the add formula keeps in use. When the far point was "clear to 70 cm" the 0–1.43 D part is hatched (assumed, not tested). When the near point is beyond arm's length its edge is dashed (upper bound). Task demands are markers; a demand outside the clear range gets a **red gap bar** and "gap x.xx D" in its label. No band (and no gaps) when focus tests are missing or near ≤ far.
- **Card** — header, lens map, strip, task table (distance cm, demand D, eye angle ° down, lens drop mm, tentative add; mean of both eyes), footnote with the tentative label, flags, footer.
- Colours: tasks take the reference categorical palette in session order; every task is also direct-labelled (overlapping zones would otherwise need a 3-colour cap). Status colours are used only for flags (with "!"/"i" icon and a word) and the red gap. Tasks beyond 8 are listed in the table but not drawn on the map (info flag `XC`).

Frame and pupil placement (**assumptions**, all parameters of `FrameSpec`):

| Parameter | Default | Notes |
|---|---|---|
| `lens_width_mm` / `lens_height_mm` / `bridge_mm` | 50 / 35 / 18 | An example frame, not a recommendation. |
| `fitting_height_mm` | `None` = lens height / 2 | Pupil height above the lens bottom. Display default, not measured. |
| pupil x | monocular PD = `abs(person.distance.cor_offset_head[eye][0])` | Falls back to the lens-box centre if missing or outside the lens. |

## 14. Flags

| Code | Severity | Raised when |
|---|---|---|
| `FS` | serious ("Check") | Lowest zone's 90th-percentile drop (either eye) is below the lens bottom: drop > fitting height. |
| `SS` | serious | `far_point.likely_short_sight` |
| `NB` | warning ("Note") | `near_point.status == "beyond_arms_length"` |
| `FI` | info | near-point D ≤ far-point D (no clear range, no add) |
| `FT` | info | focus tests missing or incomplete |
| `XT` | info | a task with `ok == false` (its failure reason) |
| `XC` | info | more than 8 tasks |

Only `FS`, `SS`, `NB` go into the SMS. No margin is applied to `FS`; a real lens bottom is rounded, so treat a near miss as a miss.

## 15. SMS format v1 (`format_sms` / `parse_sms`)

One line, `;`-separated, GSM 03.38 basic characters only (so 160 characters is one SMS):

```
NM1;NP=<near>;FP=<far>;T=<tasks>[;M=<n>];F=<flags>;NOT RX
```

| Field | Values |
|---|---|
| `NM1` | header, format version 1 |
| `NP` | near point: `<cm>` · `>65` beyond arm's length · `?` not done |
| `FP` | far point: `<cm>` blur (likely short sight) · `>70` clear to the test limit · `?` not done |
| `T` | tasks joined by `/`, or `-`. Each `<name>:<cm>,<down>,<drop>,<add>`: name = lower-case letters/digits ≤ 8; cm = median distance (demand D = 100 / cm); down = eye angle, whole °, + down; drop = lens drop, whole mm, + below; add = tentative add in D, `>` prefix = minimum, `?` = none. Unknown numbers are `?`. |
| `M` | tasks left out to stay within 160 characters (only when > 0) |
| `F` | `FS`, `SS`, `NB` joined by `,`, or `-` |
| `NOT RX` | fixed trailer: not a prescription |

Example (from the sample session): `NM1;NP=48;FP=>70;T=reading:37,20,9,1.75/sewing:29,28,13,2.25/shopcoun:62,9,4,0.5/phone:33,30,15,2;F=FS;NOT RX` (109 chars).

Fitting: names are cut to 8, then 5, then 3 characters; if still too long, tasks are dropped from the end and counted in `M`.

`parse_sms(text)` returns exactly the dict `sms_fields(session)` builds (raises `ValueError` on anything malformed):

```python
{"v": 1,
 "near": {"status": "measured" | "beyond" | "not_done", "cm": int | None},
 "far":  {"status": "blur" | "clear" | "not_done", "cm": int | None},
 "tasks": [{"name": str, "cm": int|None, "down_deg": int|None, "drop_mm": int|None,
            "add": float|None, "add_min": bool}],      # add_min is False when add is None
 "omitted_tasks": int,
 "flags": ["FS", "SS", "NB"]}
```

Round trip guaranteed by tests: `parse_sms(format_sms(d)) == d` and `format_sms(parse_sms(s)) == s`.

## 16. Report API

```python
FrameSpec(lens_width_mm=50, lens_height_mm=35, bridge_mm=18, fitting_height_mm=None)
build_report_data(session_or_path_or_dict, frame=None) -> ReportData   # rows, flags, gaps, geometry
lens_geometry(frame, mono_pd=None) -> {"R"/"L": LensGeometry};  to_picture(geom, nasal_mm, drop_mm) -> (x, y)
draw_lens_map(ax, data); draw_dioptre_strip(ax, data)                 # into any matplotlib Axes
save_lens_map(src, path, frame=None); save_dioptre_strip(src, path, frame=None); save_card(src, path, frame=None)
write_report(src, out_dir, stem="report", frame=None) -> {"lens_map", "strip", "card", "sms": path}
sms_fields(src, frame=None) -> dict; fit_sms(fields, limit=160) -> dict; format_sms(fields) -> str
build_sms(src, frame=None) -> str; parse_sms(text) -> dict; is_gsm7(text) -> bool
```

`src` may be a `Session`, its dict, a JSON path or an already built `ReportData`. Rendering uses `matplotlib.figure.Figure` directly (no pyplot), so it is safe to call from the OpenCV tools.

## 17. Known limits of the report

- Zone shape includes head sway and measurement noise; the 90 % contour is the spread of where gaze crossed the lens, not a lens design zone.
- The frame-depth check uses a rectangular lens box; rounded or tapered lens shapes have less room in the corners.
- SMS numbers are rounded to whole cm / ° / mm; the JSON keeps full precision.
- Tested: 29 tests in `tests/test_report.py` (SMS round trip and malformed input, flags, gaps, orientation, PNG width, empty session, JSON-path input). The PNGs were checked by eye on a synthetic session only, not on a real one.

---

# Patient app (`app/`, Tkinter + OpenCV, offline)

```bash
.venv\Scripts\python.exe -m app                     # live camera, full screen
.venv\Scripts\python.exe -m app --demo              # replay app/demo/demo_session.json, no camera
.venv\Scripts\python.exe -m app --demo data\session_X.json --windowed --speed 2
```

Options: `--camera N`, `--windowed`, `--silent` (no speech), `--speed` (demo replay), `--out DIR` (default `data/`).

## 18. Why Tkinter, not Streamlit (measured on the project laptop, 1280×720, FaceLandmarker running)

| | Streamlit 1.65 (`st.image` loop, server-side OpenCV) | Tkinter window |
|---|---|---|
| Frames shown per second | 24.5 | 26.5 |
| Button press during the live view | Restarts the whole script: the running loop is killed and that run's data were lost; the stream came back after 0.54 s | Handled by the event loop; stream not interrupted |
| Extra install | ~260 MB of packages, plus a browser | none (stdlib + Pillow) |

A 5 s capture or a focus trial must not be killed by a tap, so Streamlit's rerun model is the deciding problem. Inside the app the live view runs at about 15 fps (the UI thread also scales and draws each frame); enough for positioning, and measurements are taken on the worker thread at the camera rate.

## 19. Flow and controls

language → (camera starts) → look at the camera → task loop → near test (3 trials) → far test (3 trials) → result.

- **Controls:**
  - Every step is a large button or picture tile; no typing anywhere.
  - **SPACE/ENTER** press the main button (**STOP** during a focus trial). **ESC** = back, **R** = repeat the spoken prompt, **F11** = full screen, **F2** = helper panel, **Ctrl+Q** = quit (asks).
  - Mac: Ctrl+Cmd+F full screen, Cmd+Q quit.
- **Top bar:**
  - The title. **Hold it for 2 s** to open the helper panel.
  - The **step bar**: 🗣 📷 👁 📖 🔍 📋 with short names. Current step = yellow ring and bold name, done = ✅, later = dim.
  - A large **Listen again** (🔊).
- **Messages:** errors and refusals appear as a **toast** (icon + one line) above the action bar for 3 s; a new toast replaces the old one.
- **Live view (G1):**
  - **Face-oval guide**, green when the face is placed well.
  - **One coaching hint at a time** in a yellow band, in this order: show your face → more light → turn to face the camera → move into the middle → move back / come closer → keep eyes open → hold still. The rules are in `app/ui/coaching.py`; the thresholds are engineering defaults, not clinical values.
  - The distance hints only work once the person is calibrated.
  - Before every capture: a **spoken 3-2-1 countdown**, then a **progress ring** with the seconds left.
- **Language (G5):** each language's name in its own script, with a 🔊 button under it that asks the question in that language's voice.
- **Camera (G5):**
  - The patient only sees "Getting ready…". A demo or an already-calibrated camera goes straight to the Look step.
  - The A4 calibration screens are helper-only (blue "For the helper" band): they appear only when no calibration exists, or from the helper panel.
    - Hold distance by buttons (30 / 40 / 50 cm).
    - The sheet is accepted automatically when steady for 20 frames (spread < 1.5 %).
    - **Mark by hand** freezes the frame for two taps on the long edge.
  - A camera error shows a friendly line; the raw error goes in the band, with **Try again** and **Run demo**.
- **Look (G5):** a picture checklist:
  - glasses off;
  - camera at eye level — ticked live when the face centre is in the middle band of the frame;
  - look at the camera — ticked live when the frame passes the quality checks.

  Next to it, the coached live view, aiming for 35–75 cm. Then: Start → countdown → 1 s → "Done", with a visible auto-advance bar.
- **Tasks (G2):**
  - Picture tiles (📖 reading, 🪡 sewing, 📱 phone, 🏪 shop counter, 💻 computer, 🔪 cutting vegetables, ✍ writing, 🔷 other work) and a **Done** tile.
  - A done task shows ✅ and its distance ("37 cm"), and a counter says how many are done.
  - Task ids are stored in English, so reports and the SMS stay English.
  - Capture: ⬆ arrows toward the camera dot, coached live view, countdown, progress ring.
  - Success: the picture with ✅ and "Reading · 37 cm" in large text, then an auto-return to the tiles.
- **Focus tests (G3):**
  - **Intro:** a three-picture strip (card next to the camera → ⏪ closer / ⏩ away → 🛑), trial dots ● ○ ○, Start, and a small Skip.
  - **Trial screen:**
    - the live view, with the **distance in large type beside it** (never over the face) and the direction arrow;
    - a pulsing 🎤 when voice stop ("stop" / "ruko") is active;
    - a small "Never clear" / "Still clear" button;
    - **STOP across the full action bar, at least 20 % of the screen height**.
  - Far trials refuse to start beyond 55 cm.
- **Result (G4):**
  - **"For you"** (the default tab): one plain sentence per task. These come only from the existing gap fields: closer than the near point, farther than the far point, inside the clear range, or not tested.
  - **"For the eye doctor":** the lens map, the SMS, a **QR code of the SMS** (`qrcode==8.2`), **Copy message**, **Full card**, and the session file name in the helper band.
  - The disclaimer is visible on both tabs.
  - Saves `data/session_<ts>.json` (with `notes["app"]`) and `data/reports/session_<ts>_{lens_map,strip,card}.png` + `_sms.txt`.
  - **Idle reset:** after 3 minutes without input (counted from the screen change), the result screen returns to the language screen (`app/config.py` `IDLE_RESET_S`).
- **Helper panel (G6):** F2, or hold the title for 2 s. It contains:
  - text size A− / A+ (85–130 %; the screen is rebuilt at once);
  - camera status and choice of camera 0 / 1 / 2;
  - set the camera up again;
  - voice status and a voice test (the "no voice" line no longer appears on patient screens);
  - run demo;
  - the output folder.

  SPACE/ENTER don't reach the screen behind it.
- **Screenshots:** `tools/ui_snapshots.py` renders all 24 screens per language and size (see README).

## 20. Languages (one file each)

`app/lang/<code>.json`: `code`, `name` (in its own script), `order`, `font` (a Windows font with the script; Hindi uses Nirmala UI), `tts` (`windows_languages` = voice language ids in hex, `espeak_voice`, `rate`), `strings`. A new language is a new file; missing keys fall back to English, and `tests/test_app.py` fails if a file lacks a key or changes a `{placeholder}`. **The Hindi strings were written by the developer, not by a native speaker; have them reviewed.**

Text rendering: all text is drawn by Tk, which shapes Devanagari correctly on Windows; Pillow is used only for emoji (without libraqm it mis-places Hindi vowel signs).

## 21. Spoken prompts (`app/tts.py`)

Order per language (from its language file's `tts` block): **Piper** neural voice → Windows voice (SAPI through `comtypes`, classic and OneCore voices) → espeak-ng command line → silent (prompts on screen only; a one-line notice under the title says so).

| Language | Voice on the project laptop |
|---|---|
| Hindi | **Piper `hi_IN-priyamvada-medium`** (female, 22.05 kHz), `piper_length_scale` 1.1 (10 % slower) |
| English | Windows **Microsoft Ravi – English (India)** (OneCore) |

Piper setup (done here; on a fresh checkout repeat the download, the folder is gitignored):

- `piper-tts==1.8.0` in `requirements.txt` (brings `onnxruntime`; it bundles its own espeak-ng phoneme data, no system install).
- Model: `models/piper/hi_IN-priyamvada-medium.onnx` (63.5 MB) and `.onnx.json`, from `https://huggingface.co/rhasspy/piper-voices/resolve/main/hi/hi_IN/priyamvada/medium/`. Other Hindi voices there: `pratham` (male), `rohan` (male); switch with `piper_voice` in `app/lang/hi.json`.
- **Licences:** piper-tts 1.8 is GPL-3.0. pratham and priyamvada are trained on a CC BY-NC-SA 4.0 dataset (non-commercial); rohan on the IIT Madras IndicTTS licence. Fine for the hackathon; check before any commercial use.

Timing measured on the project laptop (playback intercepted, nothing played):

| | |
|---|---|
| Load model | 1.3 s |
| First synthesis (onnxruntime warm-up) | 5.7 s |
| Later synthesis | 0.05–0.1 × real time (a 10.7 s prompt in 0.65 s) |
| Hindi prompt to playback | 0.18–0.28 s new, 0 s cached |

So the app calls `Speaker.preload(...)` at start: a separate thread loads and warms the Piper voices and pre-synthesizes the first prompts while the language screen and camera start up. Synthesized prompts are cached (64). `set_language(..., wait=False)` never blocks the screen; the app shows the "no voice" notice only after the switch has finished (`speaker.pending`). Phonemes for the Hindi prompts were checked to be Devanagari-derived (e.g. रुको → `ɾˈʊkoː`). **Not checked: how it sounds** — listen with `python -m app --demo`, choose हिन्दी.

`pyttsx3` was not used: it only sees the classic SAPI voices (not the Indian-English OneCore ones), so the app drives SAPI directly with `comtypes`. Without Piper, Hindi would need a Windows Hindi voice (Settings → Time & language → Speech → Add voices) or espeak-ng; both are still picked up automatically.

## 22. Demo mode

`DemoWorker` replays a saved session: zero reference returns its person calibration, each task button replays the saved task over 5 s, focus trials animate to the saved distances (STOP still works), and the card is rebuilt from the replayed data. Any session JSON works; task buttons are the saved task names.

`app/demo/demo_session.json` (committed) is **synthetic**: generated by `tools/make_demo_session.py` from the virtual head through the real pipeline (reading, sewing, shop, phone; near point 48 cm, far clear to 70 cm). Its `notes["synthetic"]` says so.

The camera screen offers **Run demo** when the camera fails, so a live presentation can fall back without restarting.

## 23. Internals worth knowing

- `app/worker.py`: one thread owns the camera and FaceTracker; the UI polls `latest()` every 15 ms and receives job results through a queue. Jobs: `zero`, `capture(task_id)`, `trial(kind, stop_signal)`. A screen change drops late job results.
- Automatic garbage collection is switched off while the app runs and done on the Tk thread every 2 s: otherwise a background thread can free Tk images and Tcl aborts the process (seen in testing as "Windows fatal exception 0x80000003").
- Startup takes ~9.5 s for the camera and model on this laptop; it happens in the background while the language screen is shown.

## 24. Tested

- `tests/test_app.py` (13 tests): every language file complete with matching placeholders, task labels, voice selection by language id, emoji rendering, the **whole demo flow through the real Tk UI in Hindi and English** (language → … → card, SMS parsed back, files written, next person), and STOP ending a trial early.
- By eye: all screens in Hindi and English in a 1366×800 window (demo mode), and the zero-reference and A4 screens on the live camera (frames shown, quality border, ~15 fps).
- Piper: Hindi model loads, switch is instant, a prompt produces 22.05 kHz audio (`test_hindi_piper_voice_speaks`, skipped when the model is absent).
- **Not tested:** a full live run (zero reference, task capture and focus trials on the camera), touch screens, how the Hindi voice sounds, and voice STOP inside the app.

---

# Validation report and demo (`tools/make_report.py`, `DEMO.md`)

## 25. Pilot validation report

`tools/make_report.py` is now the **validation** report. The per-session card renderer that used that name moved to `tools/session_card.py` (same options).

```bash
.venv\Scripts\python.exe tools\validate.py --person P01 --repeats 5      # one participant, 5 full repeats
.venv\Scripts\python.exe tools\make_report.py                           # pools data/validation_*.csv
```

- `tools/validate.py` gained `--person` (participant code, no names) and `--repeats N` (whole protocol N times; move away and re-position between repeats). CSV name is `validation_<person>_<timestamp>.csv` with new columns `person`, `repeat`. Older CSVs without them are read as person `unknown`.
- Said vs measured: `data/said_vs_measured.csv` (template `tools/said_vs_measured_template.csv`), columns `person,task,said_cm,session,measured_cm`; the measured value is the task's median distance from the named session JSON, or `measured_cm` directly.
- Output in `data/validation_report/`: `report.md`, `distance_bland_altman.png`, `angle_bland_altman.png`, `said_vs_measured.png` (1200 px wide), `summary.json`.
- Statistics: bias with 95 % CI, SD, limits of agreement bias ± 1.96 SD with approximate CI (± t·√(3SD²/n)), MAE, MAPE (rows with reference 0 excluded); per-target table; within-subject SD from same-person repeats and repeatability coefficient 2.77·Sw. The report notes that repeated measurements from the same person are not independent (limits then too narrow).
- Every report and plot states the sample size and the word "pilot"; with no data it says "no validation data collected yet".
- **Current state (2026-11-17): no validation CSVs or saved sessions exist on the project laptop**, so no real accuracy figure exists. The tool was checked on synthetic CSVs only (`tests/test_validation_report.py`, 6 tests).

## 26. Demo

`DEMO.md`: the 60-second script (live window plus a demo-replay window on the card screen), pre-demo checklist (power, camera free, 1280×720, `cam0_1280x720` in `data/camera_calibration.json`, models, lighting, sound, fallback), and backup-video recording (OBS display capture without a webcam source; Game Bar as built-in alternative).

## 27. Printable focus card (`print/focus_card.pdf`)

`tools/make_focus_card.py` writes an A4 page with four cut-out cards, eight "look-here" dots to stick beside the camera lens, and a 50 mm print-check bar. **Print at 100 % / Actual size**; if the bar is not 50 mm, the target size is wrong.

- **Target:** each card has one boxed block of 5-point text, and the patient watches only that block. The English and digit lines are Times New Roman 5 pt, i.e. N5 at 100 %. The Hindi line is Nirmala UI at the same 5 pt; that is not a standard N-size, it is there so Hindi readers see familiar letters. The page says it is not a validated vision test chart.
- **Same card every time:** use the same card for all trials and people, because the near/far point depends on the target size.
- **How text is drawn:** with HarfBuzz (`uharfbuzz==0.56.4`, in `requirements.txt`) and drawn as vector outlines, so Devanagari is correct and every size is exact in mm. A character a font cannot draw raises an error instead of printing an empty box.
- **Needs the Windows fonts** Nirmala UI, Times New Roman and Arial.
- **Checked:** page is A4 (MediaBox), the bar renders at 50.0 mm at 300 dpi, and a 5 pt capital H is 1.17 mm tall (`tests/test_focus_card.py`, 4 tests). Not yet checked on a real printer.

## 28. macOS (Apple Silicon) support — untested on a real Mac

- **Install:** `requirements-macos.txt` is `requirements.txt` with `vosk==0.3.44`, the newest Vosk with a macOS wheel (universal2). Checked from Windows with `pip install --dry-run --platform macosx_14_0_arm64 --python-version 3.10`: every package resolves.
  - `srt`, a Vosk dependency, is pure-Python source and builds during install.
  - The highest minimum is macOS 13, from OpenCV 5 and onnxruntime.
  - **Intel Macs are not supported:** MediaPipe 1.2.3 has no x86_64 macOS wheel; the newest Intel build is 0.10.21, whose API was not checked.
- **Speech:** new `say` backend in `app/tts.py`, after Piper and Windows voices and before espeak-ng. The voice is picked by locale from the language file's `mac_locales` (en: en_IN, en_GB, en_US; hi: hi_IN), parsing `say -v ?`.
- **Icons:** `app/icons.py` uses Apple Color Emoji on macOS (Noto Color Emoji on Linux). These are bitmap fonts that only load at fixed pixel sizes, so the emoji is drawn at a strike size (160/96/64, or 109 for Noto), cropped, scaled and centred.
- **Fonts:** language files may set `font_macos` (hi: Kohinoor Devanagari, en: Helvetica Neue); the UI's other text uses Helvetica Neue on macOS.
- **Keys:** Cmd+Q and Ctrl+Cmd+F on macOS.
- **Tests:** the Mac code paths are unit-tested on Windows (say-listing parsing and voice choice, per-platform font, bitmap-strike emoji path).
- **Not run on macOS:** AVFoundation camera access and resolution, camera/microphone permission prompts, Tk rendering of Devanagari with Kohinoor, Apple Color Emoji through Pillow, sounddevice playback.
- **Focus card:** `tools/make_focus_card.py` still needs the Windows fonts; Mac users print the committed PDF.

## 29. App code layout and UI plan

- `app/main.py` is the app shell (window chrome, screen plumbing, polling, keys) and forwards navigation methods to the screens.
- The screens live in `app/screens/` (one module per step), the design tokens in `app/ui/theme.py`, the widgets in `app/ui/widgets.py`, and paths and behaviour constants in `app/config.py`.
- `tools/ui_snapshots.py` screenshots every screen (demo mode, all languages, 1366×768 and 1920×1080) into `data/ui_snapshots/`.
- `docs/UI_PLAN.md` holds the UI audit, design tokens, components, screen wireframes, and the task split for the UI work.
