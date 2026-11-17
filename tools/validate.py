"""Guided accuracy validation against a tape measure.

Run from the repo root:

    .venv\\Scripts\\python.exe tools\\validate.py
    .venv\\Scripts\\python.exe tools\\validate.py --distances 30,40,50 --drops 0,10,20 --drop-distance 40

Protocol
  1. Camera calibration (stored one is reused) and zero-reference step.
  2. Distance: for each distance, tape-measure from the camera lens to the
     eye, look at the camera, press SPACE.
  3. Drop: keep the head level as in the zero-reference step. Put the camera
     lens D cm BELOW eye level at a horizontal distance H cm (--drop-distance),
     look at it, press SPACE. Expected eye-in-head angle = atan(D / H),
     expected lens drop = 25.5 mm * D / H. (If you tilt your head down toward
     the camera the true eye-in-head angle is smaller than this.)

Repeatability: ``--repeats 5`` runs the whole protocol five times for the same
person (``--person P01``; codes only, no names). Move away and re-position
between repeats so each one is a fresh setup.

Outputs in data/: validation_<person>_<timestamp>.csv and .png; statistics are
printed. tools/make_report.py pools all CSVs into the pilot validation report.
"""
from __future__ import annotations

import argparse
import csv
import os
import time
from typing import Dict, List, Sequence

import cv2
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from common import GREEN, RED, YELLOW, ensure_camera_calibration, quality_line, render, run_zero_reference
from core import constants as C
from core.camera import default_data_dir, open_camera
from core.capture import capture_task
from core.landmarks import FaceTracker

WINDOW = "Nayan Mitra - validation"


def bland_altman(measured: Sequence[float], true: Sequence[float]) -> Dict[str, float]:
    """Agreement statistics for paired measurements.

    Returns n, mean absolute error, mean absolute percentage error, bias
    (mean of measured - true), SD of the differences and the Bland-Altman
    95 % limits of agreement (bias +/- 1.96 SD).
    """
    m, t = np.asarray(measured, dtype=float), np.asarray(true, dtype=float)
    diff = m - t
    n = int(diff.size)
    bias = float(diff.mean()) if n else float("nan")
    sd = float(diff.std(ddof=1)) if n > 1 else float("nan")
    nonzero = t != 0
    return {
        "n": n,
        "mae": float(np.abs(diff).mean()) if n else float("nan"),
        "mape": float(100.0 * np.mean(np.abs(diff[nonzero] / t[nonzero]))) if nonzero.any() else float("nan"),
        "bias": bias,
        "sd": sd,
        "loa_low": bias - 1.96 * sd,
        "loa_high": bias + 1.96 * sd,
    }


def print_stats(title: str, unit: str, stats: Dict[str, float]) -> None:
    print(f"\n{title} (n = {stats['n']})")
    print(f"  mean abs error : {stats['mae']:.2f} {unit}   ({stats['mape']:.1f} %)")
    print(f"  bias           : {stats['bias']:+.2f} {unit}")
    print(f"  Bland-Altman   : {stats['loa_low']:+.2f} .. {stats['loa_high']:+.2f} {unit} (95 % limits)")


def wait_and_capture(cap, tracker, cam, person, prompt: List[str], seconds: float, mirror: bool):
    """Show the prompt until SPACE, then capture. Returns TaskResult, None
    (skipped with K) or False (finish with Q)."""
    status = None
    while True:
        ok, frame = cap.read()
        if not ok or frame is None:
            continue
        obs = tracker.process(frame)
        lines = list(prompt) + ["SPACE = measure    K = skip    Q = finish", quality_line(obs)]
        if status:
            lines.append((status, RED))
        cv2.imshow(WINDOW, render(frame, obs, lines, mirror))
        key = cv2.waitKey(1) & 0xFF
        if key in (ord("q"), 27):
            return False
        if key == ord("k"):
            return None
        if key == ord(" "):
            def on_frame(fr, o, m, elapsed):
                cv2.imshow(WINDOW, render(fr, o, [(f"Measuring... {seconds - elapsed:.1f} s", YELLOW)], mirror))
                cv2.waitKey(1)

            result = capture_task("validation", seconds, source=cap, tracker=tracker,
                                  cam=cam, person=person, on_frame=on_frame)
            if result.ok:
                return result
            status = f"Rejected: {result.failure_reason[:90]}"


def make_plot(rows: List[dict], path: str) -> None:
    dist = [r for r in rows if r["kind"] == "distance"]
    drop = [r for r in rows if r["kind"] == "drop_angle"]
    panels = (2 if dist else 0) + (1 if drop else 0)
    if panels == 0:
        return
    fig, axes = plt.subplots(1, panels, figsize=(5.2 * panels, 4.6), squeeze=False)
    axes = list(axes[0])
    if dist:
        t = np.array([r["true"] for r in dist])
        m = np.array([r["measured"] for r in dist])
        ax = axes.pop(0)
        lim = [0, max(t.max(), m.max()) * 1.1]
        ax.plot(lim, lim, "k--", lw=1, label="identity")
        ax.plot(t, m, "o")
        ax.set(xlabel="tape measure (cm)", ylabel="measured (cm)", title="Working distance", xlim=lim, ylim=lim)
        ax.legend()
        ax = axes.pop(0)
        s = bland_altman(m, t)
        ax.plot((m + t) / 2, m - t, "o")
        ax.axhline(s["bias"], color="C1", label=f"bias {s['bias']:+.2f} cm")
        if np.isfinite(s["sd"]):
            ax.axhline(s["loa_low"], color="C3", ls="--", label=f"95% limits {s['loa_low']:+.2f} / {s['loa_high']:+.2f}")
            ax.axhline(s["loa_high"], color="C3", ls="--")
        ax.axhline(0, color="k", lw=0.5)
        ax.set(xlabel="mean of measured and tape (cm)", ylabel="measured - tape (cm)", title="Bland-Altman, distance")
        ax.legend()
    if drop:
        t = np.array([r["true"] for r in drop])
        m = np.array([r["measured"] for r in drop])
        ax = axes.pop(0)
        lim = [min(t.min(), m.min()) - 3, max(t.max(), m.max()) + 3]
        ax.plot(lim, lim, "k--", lw=1, label="identity")
        ax.plot(t, m, "o")
        ax.set(xlabel="expected eye-in-head angle (deg)", ylabel="measured (deg)", title="Downgaze from camera drop")
        ax.legend()
    fig.tight_layout()
    fig.savefig(path, dpi=130)
    plt.close(fig)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--camera", type=int, default=0)
    ap.add_argument("--a4-distance-cm", type=float, default=40.0)
    ap.add_argument("--recalibrate", action="store_true")
    ap.add_argument("--no-mirror", action="store_true")
    ap.add_argument("--distances", default="20,30,40,50,60,70", help="tape distances in cm")
    ap.add_argument("--drops", default="0,10,20", help="camera drops below eye level in cm ('' to skip)")
    ap.add_argument("--drop-distance", type=float, default=40.0, help="horizontal eye-camera distance for drops, cm")
    ap.add_argument("--seconds", type=float, default=2.0)
    ap.add_argument("--person", default="P01",
                    help="participant code written into the CSV (no names; e.g. P01)")
    ap.add_argument("--repeats", type=int, default=1,
                    help="run the whole protocol this many times (5 for the repeatability table)")
    args = ap.parse_args()
    mirror = not args.no_mirror
    distances = [float(x) for x in args.distances.split(",") if x.strip()]
    drops = [float(x) for x in args.drops.split(",") if x.strip()]

    rows: List[dict] = []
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
            person, _ = zero
            finished = False
            for rep in range(1, args.repeats + 1):
                if finished:
                    break
                tag = f"[{args.person} repeat {rep}/{args.repeats}] "
                for d in distances:
                    res = wait_and_capture(cap, tracker, cam, person, [
                        (f"{tag}DISTANCE {d:.0f} cm: tape-measure camera lens to your eye", GREEN),
                        "Sit so the tape reads that distance, then look at the camera."
                        + ("  (Move away and re-position between repeats.)" if args.repeats > 1 else ""),
                    ], args.seconds, mirror)
                    if res is False:
                        finished = True
                        break
                    if res is None:
                        continue
                    measured = res.median("distance_mm") / 10.0
                    rows.append({"person": args.person, "repeat": rep,
                                 "kind": "distance", "unit": "cm", "true": d, "measured": measured,
                                 "error": measured - d, "error_pct": 100.0 * (measured - d) / d,
                                 "iqr": res.stats["distance_mm"]["iqr"] / 10.0, "n_valid": res.n_valid,
                                 "head_pitch_deg": res.median("head_pitch_deg")})
                    print(f"{tag}[distance] true {d:.1f} cm  measured {measured:.1f} cm  error {measured - d:+.2f} cm")
                for drop in ([] if finished else drops):
                    expected = float(np.degrees(np.arctan2(drop, args.drop_distance)))
                    res = wait_and_capture(cap, tracker, cam, person, [
                        (f"{tag}DROP {drop:.0f} cm: camera lens {drop:.0f} cm BELOW eye level, "
                         f"{args.drop_distance:.0f} cm away horizontally", GREEN),
                        "Keep your head level (as in calibration); look at the camera with your eyes.",
                    ], args.seconds, mirror)
                    if res is False:
                        finished = True
                        break
                    if res is None:
                        continue
                    measured = res.median("vertical_deg")
                    lens = 0.5 * (res.median("R_lens_drop_mm") + res.median("L_lens_drop_mm"))
                    rows.append({"person": args.person, "repeat": rep,
                                 "kind": "drop_angle", "unit": "deg", "true": expected, "measured": measured,
                                 "error": measured - expected,
                                 "error_pct": 100.0 * (measured - expected) / expected if expected else float("nan"),
                                 "iqr": res.stats["vertical_deg"]["iqr"], "n_valid": res.n_valid,
                                 "head_pitch_deg": res.median("head_pitch_deg")})
                    print(f"{tag}[drop] {drop:.0f} cm: expected {expected:.1f} deg  measured {measured:.1f} deg  "
                          f"lens drop {lens:.1f} mm (expected {C.LENS_DISTANCE_MM * drop / args.drop_distance:.1f} mm)")
    finally:
        cap.release()
        cv2.destroyAllWindows()

    if not rows:
        print("No measurements recorded.")
        return
    stamp = time.strftime("%Y%m%d_%H%M%S")
    csv_path = os.path.join(default_data_dir(), f"validation_{args.person}_{stamp}.csv")
    with open(csv_path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    png_path = csv_path.replace(".csv", ".png")
    make_plot(rows, png_path)

    for kind, title, unit in (("distance", "Working distance", "cm"), ("drop_angle", "Downgaze angle", "deg")):
        sel = [r for r in rows if r["kind"] == kind]
        if sel:
            print_stats(title, unit, bland_altman([r["measured"] for r in sel], [r["true"] for r in sel]))
    print(f"\nCSV : {csv_path}\nPlot: {png_path}")


if __name__ == "__main__":
    main()
