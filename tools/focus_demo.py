"""Nayan Mitra focus tests: near point, far point, tentative add per task.

Run from the repo root (after tools/live_demo.py has saved a session with tasks):

    .venv\\Scripts\\python.exe tools\\focus_demo.py
    .venv\\Scripts\\python.exe tools\\focus_demo.py --session data\\session_20261117_140211.json
    .venv\\Scripts\\python.exe tools\\focus_demo.py --new --no-voice

What you need: a printed fine-text target fixed right beside the camera lens.

Flow
  1. The newest data/session_*.json is loaded for its captured tasks (use
     --session to pick one, --new to start empty). Its person calibration can
     be reused (SPACE) or redone (Z).
  2. Near point, 3 trials: start where the text is clear, press SPACE, move
     the camera slowly CLOSER; say "stop" / "ruko" or press SPACE the moment
     the text blurs.
  3. Far point, 3 trials: start close, move slowly AWAY; signal at blur. The
     trial ends by itself at 70 cm if the text is still clear.
  4. Summary; S saves a new session file that includes the results.

Keys during a trial: SPACE = blur now, X = no end point (near: text never
clear; far: still clear at full reach), Q = cancel this trial.

Voice is optional (see core/focus_tests.py, VoskStopSignal); without the
vosk package or a model folder the spacebar alone runs the whole test.
Not a prescription: every add is tentative, for professional confirmation.
"""
from __future__ import annotations

import argparse
import glob
import math
import os

import cv2

from common import GREEN, RED, WHITE, YELLOW, ensure_camera_calibration, quality_line, render, run_zero_reference
from core.camera import default_data_dir, open_camera, require_matching_resolution, CameraError
from core.capture import Session, measure_frame
from core.focus_tests import (
    FAR_LIMIT_MM, N_TRIALS, NEAR_LIMIT_MM, TENTATIVE_LABEL, CombinedStopSignal, KeyStopSignal,
    VoskStopSignal, build_focus_profile, run_point_trial, write_to_session,
)
from core.landmarks import FaceTracker

WINDOW = "Nayan Mitra - focus tests"
SPACE_GUARD_S = 0.7      # ignore SPACE right after a trial starts (key repeat)
FAR_START_MAX_MM = 550.0  # a far trial must start clearly inside the 70 cm limit

INSTRUCTIONS = {
    "near": ["NEAR POINT: start where the text beside the camera is CLEAR (about 40 cm)",
             "Then move the camera slowly CLOSER until the text just blurs"],
    "far": ["FAR POINT: start CLOSE, where the text beside the camera is clear (about 30 cm)",
            "Then move the camera slowly AWAY until the text just blurs"],
}


def latest_session_path() -> str:
    files = sorted(glob.glob(os.path.join(default_data_dir(), "session_*.json")))
    return files[-1] if files else ""


def choose_person(cap, tracker, cam, session, mirror):
    """Reuse the loaded session's person calibration or run the zero-reference step."""
    if session.person is not None:
        while True:
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            obs = tracker.process(frame)
            cv2.imshow(WINDOW, render(frame, obs, [
                f"Loaded session from {session.created} with {len(session.tasks)} task(s)",
                "SPACE = same person, reuse its calibration    Z = new zero reference    Q = quit",
            ], mirror))
            key = cv2.waitKey(1) & 0xFF
            if key in (ord("q"), 27):
                return None
            if key == ord(" "):
                return session.person
            if key == ord("z"):
                break
    zero = run_zero_reference(cap, tracker, cam, WINDOW, mirror)
    return None if zero is None else zero[0]


def wait_for_start(cap, tracker, cam, person, kind, index, done, message, mirror):
    """Ready screen. Returns "start", "skip" or "quit"."""
    while True:
        ok, frame = cap.read()
        if not ok or frame is None:
            continue
        obs = tracker.process(frame)
        m = measure_frame(obs, cam, person)
        lines = [(INSTRUCTIONS[kind][0], GREEN), INSTRUCTIONS[kind][1],
                 f"Trial {index}/{N_TRIALS}.   SPACE = start    K = skip this test    Q = quit",
                 f"Distance now: {m.distance_mm / 10:.1f} cm" if math.isfinite(m.distance_mm) else "Distance now: --",
                 quality_line(obs)]
        lines += [f"  done: {d}" for d in done]
        if message:
            lines.append((message, RED))
        cv2.imshow(WINDOW, render(frame, obs, lines, mirror))
        key = cv2.waitKey(1) & 0xFF
        if key in (ord("q"), 27):
            return "quit"
        if key == ord("k"):
            return "skip"
        if key == ord(" "):
            if kind == "far" and math.isfinite(m.distance_mm) and m.distance_mm > FAR_START_MAX_MM:
                message = f"Start closer than {FAR_START_MAX_MM / 10:.0f} cm, where the text is clear"
                continue
            return "start"


def describe(trial) -> str:
    if trial.outcome == "limit":
        return "no end point" + (f" (at {trial.distance_mm / 10:.1f} cm)" if trial.distance_mm else "")
    return f"{trial.distance_mm / 10:.1f} cm = {1000 / trial.distance_mm:.2f} D  [{trial.signal}]"


def run_test(kind, cap, tracker, cam, person, stop, key_signal, mirror):
    """Collect N_TRIALS usable trials. Returns (trials, quit_requested)."""
    trials, message = [], ""
    verb = "CLOSER" if kind == "near" else "AWAY"
    while len(trials) < N_TRIALS:
        choice = wait_for_start(cap, tracker, cam, person, kind, len(trials) + 1,
                                [describe(t) for t in trials], message, mirror)
        if choice == "quit":
            return trials, True
        if choice == "skip":
            return trials, False

        def on_frame(frame, obs, m, distance, elapsed):
            shown = f"{distance / 10:.1f} cm" if math.isfinite(distance) else "--"
            cv2.imshow(WINDOW, render(frame, obs, [
                (f"Move slowly {verb}.  Distance {shown}", YELLOW),
                (f"When the text blurs: HOLD STILL, then {stop.description}", GREEN),
                "X = no end point    Q = cancel trial",
                quality_line(obs),
            ], mirror))
            key = cv2.waitKey(1) & 0xFF
            if key == ord(" ") and elapsed > SPACE_GUARD_S:
                key_signal.trigger("key")
            elif key == ord("x"):
                return "limit"
            elif key in (ord("q"), 27):
                return "abort"
            return None

        trial = run_point_trial(kind, source=cap, tracker=tracker, cam=cam, person=person,
                                stop=stop, on_frame=on_frame)
        if trial.usable:
            trials.append(trial)
            message = ""
            print(f"[{kind}] trial {len(trials)}: {describe(trial)}")
        else:
            message = {"aborted": "Trial cancelled", "timeout": "No signal received - trial timed out",
                       "no_measurement": "Face not visible at the signal - repeat"}.get(trial.outcome, trial.outcome)
    return trials, False


def show_summary(cap, lines, mirror) -> bool:
    """Show the result lines. Returns True if the user chose to save."""
    while True:
        ok, frame = cap.read()
        if not ok or frame is None:
            continue
        text = [("RESULT - " + TENTATIVE_LABEL, YELLOW)] + [l[:118] for l in lines] + [
            ("S = save session with these results    Q = quit without saving", WHITE)]
        cv2.imshow(WINDOW, render(frame, None, text, mirror))
        key = cv2.waitKey(30) & 0xFF
        if key == ord("s"):
            return True
        if key in (ord("q"), 27):
            return False


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--camera", type=int, default=0)
    ap.add_argument("--session", default="", help="session JSON to extend (default: newest in data/)")
    ap.add_argument("--new", action="store_true", help="ignore saved sessions; start with no tasks")
    ap.add_argument("--no-voice", action="store_true", help="spacebar only")
    ap.add_argument("--no-mirror", action="store_true")
    ap.add_argument("--a4-distance-cm", type=float, default=40.0)
    ap.add_argument("--recalibrate", action="store_true")
    args = ap.parse_args()
    mirror = not args.no_mirror

    cap, width, height = open_camera(args.camera)
    stop = None
    try:
        cam = ensure_camera_calibration(cap, args.camera, width, height, args.a4_distance_cm, args.recalibrate)
        if cam is None:
            return
        path = "" if args.new else (args.session or latest_session_path())
        session = Session(camera=cam)
        if path:
            loaded = Session.load(path)
            try:
                require_matching_resolution(loaded.camera, width, height)
                session = loaded
                session.camera = cam
                print(f"[session] loaded {path}: {len(session.tasks)} task(s)")
            except CameraError as exc:
                print(f"[session] {path} not used: {exc}")
        else:
            print("[session] no saved session: near/far points will be measured, but there are no tasks "
                  "to compute an add for. Capture tasks in tools/live_demo.py and save with S first.")

        key_signal = KeyStopSignal()
        voice, status = (None, "voice disabled (--no-voice)") if args.no_voice else VoskStopSignal.create()
        print(f"[stop signal] {status}; spacebar always works")
        stop = CombinedStopSignal(voice, key_signal)

        with FaceTracker() as tracker:
            cv2.namedWindow(WINDOW)
            person = choose_person(cap, tracker, cam, session, mirror)
            if person is None:
                return
            session.person = person

            near, quit_now = run_test("near", cap, tracker, cam, person, stop, key_signal, mirror)
            far = []
            if not quit_now:
                far, quit_now = run_test("far", cap, tracker, cam, person, stop, key_signal, mirror)
            if not near and not far:
                print("No trials recorded.")
                return

            profile = build_focus_profile(near, far, session.tasks)
            lines = profile.summary_lines()
            print("\n=== Focus tests (" + TENTATIVE_LABEL + ") ===")
            for line in lines:
                print("  " + line)
            if show_summary(cap, lines, mirror):
                write_to_session(session, profile)
                print(f"[session] saved {session.save()}")
            else:
                print("[session] not saved")
    finally:
        if stop is not None:
            stop.close()
        cap.release()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
