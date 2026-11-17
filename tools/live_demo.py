"""Nayan Mitra live demo: calibrate, then live overlay and task capture.

Run from the repo root:

    .venv\\Scripts\\python.exe tools\\live_demo.py --a4-distance-cm 40

Steps:
  1. A4 step (only if this camera + resolution has no stored calibration, or
     with --recalibrate): hold an A4 sheet at the stated distance.
  2. Zero-reference step: camera at eye level, glasses off, look into the lens.
  3. Live view. Keys:
        C  capture a 5 s task (names cycle through --tasks)
        S  save the session to data/session_<timestamp>.json
        Z  redo the zero-reference step
        N  optional near-pose refinement (sit ~25 cm, look at the camera)
        Q  quit
"""
from __future__ import annotations

import argparse
from collections import deque

import cv2
import numpy as np

from common import (
    GREEN, RED, WHITE, YELLOW, collect_observations, ensure_camera_calibration, put_lines,
    quality_line, render, run_zero_reference,
)
from core import constants as C
from core.camera import open_camera
from core.capture import Session, capture_task, measure_frame
from core.distance import refine_setback
from core.landmarks import FaceTracker

WINDOW = "Nayan Mitra - live"
LENS_HALF_MM = 20.0   # half-size of the lens inset in mm (display only)


def smoothed(history, quantity: str) -> float:
    vals = [m.value(quantity) for m in history]
    vals = [v for v in vals if np.isfinite(v)]
    return float(np.median(vals)) if vals else float("nan")


def measurement_lines(history) -> list:
    if not history:
        return ["(no valid measurement yet)"]
    g = lambda q: smoothed(history, q)
    lines = [f"Distance {g('distance_mm') / 10:5.1f} cm    Focusing demand {g('demand_D'):.2f} D"]
    for eye in ("R", "L"):
        lines.append(
            f"{eye} eye-in-head: down {g(eye + '_vertical_deg'):+5.1f} deg  nasal {g(eye + '_horizontal_deg'):+5.1f} deg"
            f"   lens: drop {g(eye + '_lens_drop_mm'):+5.1f} mm  nasal {g(eye + '_lens_nasal_mm'):+5.1f} mm"
        )
    lines.append(f"Head vs camera: yaw {g('head_yaw_deg'):+.0f}  pitch {g('head_pitch_deg'):+.0f}  roll {g('head_roll_deg'):+.0f} deg")
    return lines


def draw_lens_inset(view: np.ndarray, history, tasks) -> None:
    """Two lens outlines (subject's R on the left, as the clinician sees the
    patient) with the live gaze crossing point and finished task medians."""
    h, w = view.shape[:2]
    radius, gap = 70, 20
    cy = h - radius - 40
    centres = {"R": (w - 3 * radius - gap - 20, cy), "L": (w - radius - 20, cy)}
    scale = radius / LENS_HALF_MM
    nasal_dir = {"R": +1, "L": -1}   # screen x direction of "toward the nose"
    for eye, (cx, cy_) in centres.items():
        cv2.circle(view, (cx, cy_), radius, WHITE, 1, cv2.LINE_AA)
        cv2.drawMarker(view, (cx, cy_), WHITE, cv2.MARKER_CROSS, 8, 1)
        cv2.putText(view, eye, (cx - 6, cy_ - radius - 8), cv2.FONT_HERSHEY_SIMPLEX, 0.6, WHITE, 1, cv2.LINE_AA)

        def to_px(nasal, drop):
            return (int(round(cx + nasal_dir[eye] * nasal * scale)), int(round(cy_ + drop * scale)))

        for t in tasks:
            if t.ok:
                p = to_px(t.median(f"{eye}_lens_nasal_mm"), t.median(f"{eye}_lens_drop_mm"))
                cv2.circle(view, p, 5, YELLOW, 1, cv2.LINE_AA)
        if history:
            nasal, drop = smoothed(history, f"{eye}_lens_nasal_mm"), smoothed(history, f"{eye}_lens_drop_mm")
            if np.isfinite(nasal) and np.isfinite(drop):
                cv2.circle(view, to_px(nasal, drop), 5, GREEN, -1, cv2.LINE_AA)
    cv2.putText(view, "lens map (+ = straight ahead, down = lower in lens)",
                (w - 4 * radius - gap - 60, h - 12), cv2.FONT_HERSHEY_SIMPLEX, 0.45, WHITE, 1, cv2.LINE_AA)


def task_summary(t) -> str:
    if not t.ok:
        return f"{t.name}: FAILED - {t.failure_reason}"
    return (f"{t.name}: {t.median('distance_mm') / 10:.1f} cm, {t.median('demand_D'):.2f} D, "
            f"down {t.median('vertical_deg'):+.1f} deg, drop R {t.median('R_lens_drop_mm'):+.1f} / "
            f"L {t.median('L_lens_drop_mm'):+.1f} mm  ({t.n_valid}/{t.n_frames} frames)")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--camera", type=int, default=0)
    ap.add_argument("--a4-distance-cm", type=float, default=40.0,
                    help="tape-measured camera-to-sheet distance for the A4 step")
    ap.add_argument("--recalibrate", action="store_true", help="redo the A4 step")
    ap.add_argument("--no-mirror", action="store_true", help="do not mirror the displayed image")
    ap.add_argument("--tasks", default="reading,sewing,counter,phone",
                    help="comma-separated task names used by successive C presses")
    ap.add_argument("--seconds", type=float, default=C.CAPTURE_SECONDS)
    args = ap.parse_args()
    mirror = not args.no_mirror
    names = [n.strip() for n in args.tasks.split(",") if n.strip()]

    cap, width, height = open_camera(args.camera)
    try:
        cam = ensure_camera_calibration(cap, args.camera, width, height, args.a4_distance_cm, args.recalibrate)
        if cam is None:
            return
        with FaceTracker() as tracker:
            cv2.namedWindow(WINDOW)
            zero = run_zero_reference(cap, tracker, cam, WINDOW, mirror)
            if zero is None:
                return
            person, far_obs = zero
            session = Session(camera=cam, person=person)
            history = deque(maxlen=8)
            status = ("Calibrated. C = capture, S = save", GREEN)

            while True:
                ok, frame = cap.read()
                if not ok or frame is None:
                    continue
                obs = tracker.process(frame)
                m = measure_frame(obs, cam, person)
                if m.valid:
                    history.append(m)
                next_name = names[len(session.tasks) % len(names)]
                lines = measurement_lines(history) + [
                    quality_line(obs),
                    f"C capture '{next_name}' ({args.seconds:.0f} s)   S save   Z zero-ref   N near refine   Q quit",
                    status,
                ]
                view = render(frame, obs, lines, mirror)
                draw_lens_inset(view, history, session.tasks)
                cv2.imshow(WINDOW, view)
                key = cv2.waitKey(1) & 0xFF

                if key in (ord("q"), 27):
                    break
                if key == ord("c"):
                    def on_frame(fr, o, mm, elapsed):
                        v = render(fr, o, [
                            (f"CAPTURING '{next_name}': keep looking at the dot beside the camera  "
                             f"{args.seconds - elapsed:.1f} s", YELLOW),
                            quality_line(o),
                        ], mirror)
                        cv2.imshow(WINDOW, v)
                        return (cv2.waitKey(1) & 0xFF) not in (ord("q"), 27)

                    result = capture_task(next_name, args.seconds, source=cap, tracker=tracker,
                                          cam=cam, person=person, on_frame=on_frame)
                    session.add_task(result)
                    print("[task]", task_summary(result))
                    status = (task_summary(result)[:110], GREEN if result.ok else RED)
                elif key == ord("s"):
                    path = session.save()
                    print(f"[session] saved {path}")
                    status = (f"Saved {path}", GREEN)
                elif key == ord("z"):
                    zero = run_zero_reference(cap, tracker, cam, WINDOW, mirror)
                    if zero is not None:
                        person, far_obs = zero
                        session.person = person
                        history.clear()
                        status = ("Zero reference redone", GREEN)
                elif key == ord("n"):
                    near = collect_observations(
                        cap, tracker, WINDOW, C.CALIBRATION_SECONDS,
                        ["NEAR REFINE: glasses off, ~25 cm, look into the camera lens"], mirror)
                    try:
                        person.distance = refine_setback(far_obs, near, cam)
                        history.clear()
                        status = (f"Corner setback refined to {person.distance.setback_mm:.1f} mm", GREEN)
                    except ValueError as exc:
                        status = (f"Near refine failed: {exc}", RED)
                    print("[near-refine]", status[0])
    finally:
        cap.release()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
