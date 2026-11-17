"""Pilot validation report: Bland-Altman plots, error/repeatability table, said-vs-measured chart.

Run from the repo root:

    .venv\\Scripts\\python.exe tools\\make_report.py
    .venv\\Scripts\\python.exe tools\\make_report.py --csv "data\\validation_P0*.csv" --said data\\said_vs_measured.csv

Inputs
  * Validation CSVs written by tools/validate.py (default: data/validation_*.csv).
    Columns used: kind ("distance" | "drop_angle"), true, measured, and, from
    the current validate.py, person and repeat. Older CSVs without those are
    read as person "unknown", repeat = file order.
    Repeatability needs the same person measured more than once at the same
    target: ``tools/validate.py --person P01 --repeats 5``.
  * Said-vs-measured CSV (default: data/said_vs_measured.csv; template in
    tools/said_vs_measured_template.csv). One row per person and task:
        person,task,said_cm,session,measured_cm
    said_cm = the distance the person SAYS they hold the work at (asked
    before measuring); session = a saved session JSON (file name in --sessions
    or a path) whose task of that name gives the measured median distance;
    or fill measured_cm directly and leave session empty.

Output (default data/validation_report/): report.md, distance_bland_altman.png,
angle_bland_altman.png, said_vs_measured.png, summary.json.

The report always states the sample size and calls the study a pilot.
Statistics (no clinical numbers are assumed):
  bias = mean(measured - reference); 95 % limits of agreement = bias +/- 1.96 SD
  (Bland & Altman 1986); approximate 95 % CI of a limit = +/- t * sqrt(3 SD^2 / n);
  within-subject SD Sw = sqrt(mean of the variances of repeats at the same
  person and target); repeatability coefficient = 2.77 Sw (1.96 * sqrt(2)): two
  repeats on the same person differ by less than this 95 % of the time
  (Bland & Altman, BMJ 1996;313:744).
"""
from __future__ import annotations

import argparse
import csv
import glob
import json
import math
import os
import sys
import time
from collections import defaultdict
from typing import Dict, Iterable, List, Optional, Sequence

import numpy as np

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

KINDS = {
    "distance": {"title": "Working distance vs tape measure", "unit": "cm", "file": "distance_bland_altman.png"},
    "drop_angle": {"title": "Downgaze angle vs camera-drop geometry", "unit": "deg", "file": "angle_bland_altman.png"},
}

# Reference data-viz palette (light): ink, categorical slots, recessive grid.
INK, INK2, INK3, SURFACE = "#0b0b0b", "#52514e", "#8a8883", "#fcfcfb"
SERIES = ("#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948")


# --------------------------------------------------------------------------
# Loading
# --------------------------------------------------------------------------

def _num(x) -> float:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return float("nan")
    return v


def load_validation(paths: Sequence[str]) -> List[dict]:
    """Rows from validate.py CSVs: kind, true, measured, person, repeat, source."""
    rows: List[dict] = []
    file_index: Dict[str, int] = defaultdict(int)
    for path in sorted(paths):
        with open(path, newline="", encoding="utf-8") as fh:
            records = list(csv.DictReader(fh))
        has_person = bool(records) and "person" in records[0]
        file_repeat = None
        if not has_person:
            file_index["unknown"] += 1
            file_repeat = file_index["unknown"]
        for r in records:
            true, measured = _num(r.get("true")), _num(r.get("measured"))
            if r.get("kind") not in KINDS or not (math.isfinite(true) and math.isfinite(measured)):
                continue
            rows.append({
                "kind": r["kind"],
                "true": true,
                "measured": measured,
                "person": (r.get("person") or "unknown").strip() if has_person else "unknown",
                "repeat": int(_num(r.get("repeat"))) if has_person and math.isfinite(_num(r.get("repeat"))) else file_repeat,
                "source": os.path.basename(path),
            })
    return rows


def load_said(path: str, sessions_dir: str) -> List[dict]:
    """Said-vs-measured pairs; measured comes from measured_cm or the named session's task."""
    from core.capture import Session

    out: List[dict] = []
    if not path or not os.path.isfile(path):
        return out
    with open(path, newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            said = _num(r.get("said_cm"))
            measured = _num(r.get("measured_cm"))
            note = ""
            sess = (r.get("session") or "").strip()
            if not math.isfinite(measured) and sess:
                spath = sess if os.path.isfile(sess) else os.path.join(sessions_dir, sess)
                if os.path.isfile(spath):
                    task = next((t for t in Session.load(spath).tasks if t.ok and t.name == r.get("task")), None)
                    if task is not None:
                        measured = task.median("distance_mm") / 10.0
                    else:
                        note = f"task '{r.get('task')}' not in {sess}"
                else:
                    note = f"session {sess} not found"
            out.append({"person": (r.get("person") or "").strip(), "task": (r.get("task") or "").strip(),
                        "said_cm": said, "measured_cm": measured, "note": note})
    return out


# --------------------------------------------------------------------------
# Statistics
# --------------------------------------------------------------------------

def agreement(measured: Sequence[float], reference: Sequence[float]) -> dict:
    """Bias, SD, limits of agreement with approximate 95 % CIs, MAE, MAPE."""
    from scipy import stats

    m, t = np.asarray(measured, float), np.asarray(reference, float)
    d = m - t
    n = int(d.size)
    out = {"n": n, "bias": float("nan"), "sd": float("nan"), "bias_ci": float("nan"),
           "loa_low": float("nan"), "loa_high": float("nan"), "loa_ci": float("nan"),
           "mae": float("nan"), "mape": float("nan")}
    if n == 0:
        return out
    out["bias"] = float(d.mean())
    out["mae"] = float(np.abs(d).mean())
    nz = t != 0
    if nz.any():
        out["mape"] = float(100.0 * np.mean(np.abs(d[nz] / t[nz])))
    if n >= 2:
        sd = float(d.std(ddof=1))
        tq = float(stats.t.ppf(0.975, n - 1))
        out.update(sd=sd, bias_ci=tq * sd / math.sqrt(n), loa_low=out["bias"] - 1.96 * sd,
                   loa_high=out["bias"] + 1.96 * sd, loa_ci=tq * math.sqrt(3.0 * sd * sd / n))
    return out


def _target(x: float) -> float:
    return round(x, 1)


def repeatability(rows: Sequence[dict]) -> dict:
    """Within-subject SD over (person, target) groups with >= 2 repeats."""
    groups: Dict[tuple, List[float]] = defaultdict(list)
    for r in rows:
        groups[(r["person"], _target(r["true"]))].append(r["measured"])
    variances = [np.var(v, ddof=1) for v in groups.values() if len(v) >= 2]
    used = [v for v in groups.values() if len(v) >= 2]
    if not variances:
        return {"groups": 0, "measurements": 0, "people": 0, "sw": float("nan"), "rc": float("nan"),
                "repeats_min": 0, "repeats_max": 0}
    sw = float(math.sqrt(np.mean(variances)))
    people = {k[0] for k, v in groups.items() if len(v) >= 2}
    return {"groups": len(used), "measurements": int(sum(len(v) for v in used)), "people": len(people),
            "sw": sw, "rc": 2.77 * sw, "repeats_min": min(len(v) for v in used), "repeats_max": max(len(v) for v in used)}


def per_target(rows: Sequence[dict]) -> List[dict]:
    """One line per reference value: n, people, mean measured, mean error, within-person repeat SD."""
    by: Dict[float, List[dict]] = defaultdict(list)
    for r in rows:
        by[_target(r["true"])].append(r)
    out = []
    for target in sorted(by):
        rs = by[target]
        errs = np.array([r["measured"] - r["true"] for r in rs])
        rep = repeatability(rs)
        out.append({"target": target, "n": len(rs), "people": len({r["person"] for r in rs}),
                    "mean_measured": float(np.mean([r["measured"] for r in rs])),
                    "mean_error": float(errs.mean()), "mean_abs_error": float(np.abs(errs).mean()),
                    "repeat_sd": rep["sw"]})
    return out


def said_stats(pairs: Sequence[dict]) -> dict:
    ok = [p for p in pairs if math.isfinite(p["said_cm"]) and math.isfinite(p["measured_cm"]) and p["said_cm"] > 0]
    if not ok:
        return {"n": 0, "people": 0}
    diff = np.array([p["measured_cm"] - p["said_cm"] for p in ok])
    ratio = np.array([p["measured_cm"] / p["said_cm"] for p in ok])
    return {"n": len(ok), "people": len({p["person"] for p in ok}), "mean_diff": float(diff.mean()),
            "median_ratio": float(np.median(ratio)),
            "closer_than_said": int((diff < 0).sum()), "further_than_said": int((diff > 0).sum())}


# --------------------------------------------------------------------------
# Plots (matplotlib Figure, no pyplot)
# --------------------------------------------------------------------------

def _figure(w_in: float = 8.0, h_in: float = 5.0):
    from matplotlib.figure import Figure

    fig = Figure(figsize=(w_in, h_in), dpi=150, facecolor=SURFACE)
    ax = fig.add_axes([0.11, 0.14, 0.62, 0.72])
    ax.set_facecolor(SURFACE)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(INK3)
    ax.tick_params(colors=INK2, labelsize=9)
    ax.grid(True, color="#e6e4df", lw=0.6)
    ax.set_axisbelow(True)
    return fig, ax


def _person_colours(people: Iterable[str]) -> Dict[str, str]:
    people = sorted(set(people))
    return {p: SERIES[i] if i < len(SERIES) else INK3 for i, p in enumerate(people)}


def plot_bland_altman(rows: Sequence[dict], kind: str, path: str) -> Optional[str]:
    rows = [r for r in rows if r["kind"] == kind]
    if not rows:
        return None
    info = KINDS[kind]
    unit = info["unit"]
    a = agreement([r["measured"] for r in rows], [r["true"] for r in rows])
    fig, ax = _figure()
    colours = _person_colours(r["person"] for r in rows)
    for person, colour in colours.items():
        rs = [r for r in rows if r["person"] == person]
        mean = [(r["measured"] + r["true"]) / 2 for r in rs]
        diff = [r["measured"] - r["true"] for r in rs]
        ax.scatter(mean, diff, s=42, color=colour, edgecolors=SURFACE, linewidths=1.5, zorder=3, label=person)
    ax.axhline(0, color=INK3, lw=0.8, zorder=1)
    x1 = ax.get_xlim()[1]
    lines = [(a["bias"], "-", f"bias {a['bias']:+.2f} {unit}")]
    if math.isfinite(a["sd"]):
        lines += [(a["loa_high"], "--", f"+1.96 SD {a['loa_high']:+.2f}"), (a["loa_low"], "--", f"−1.96 SD {a['loa_low']:+.2f}")]
    for y, ls, label in lines:
        ax.axhline(y, color=INK, lw=1.2, ls=ls, zorder=2)
        ax.annotate(label, (1.0, y), xycoords=("axes fraction", "data"), xytext=(6, 0), textcoords="offset points",
                    va="center", fontsize=9, color=INK)
    ax.set_xlim(right=x1)
    ax.set_xlabel(f"Mean of measured and reference ({unit})", color=INK2, fontsize=9.5)
    ax.set_ylabel(f"Measured − reference ({unit})", color=INK2, fontsize=9.5)
    people = len(colours)
    fig.text(0.11, 0.93, info["title"], fontsize=12, fontweight="bold", color=INK)
    fig.text(0.11, 0.885, f"Pilot · n = {a['n']} measurements from {people} {'person' if people == 1 else 'people'}",
             fontsize=9, color=INK2)
    if people > 1:  # below the plot, clear of the bias / limit labels on the right
        ax.set_position([0.11, 0.22, 0.62, 0.64])
        ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.17), ncol=min(people, 8), frameon=False, fontsize=8.5,
                  labelcolor=INK2, handletextpad=0.3, columnspacing=1.2)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    fig.savefig(path, facecolor=SURFACE)
    return path


def plot_said(pairs: Sequence[dict], path: str) -> Optional[str]:
    ok = [p for p in pairs if math.isfinite(p["said_cm"]) and math.isfinite(p["measured_cm"])]
    if not ok:
        return None
    fig, ax = _figure(8.0, 5.6)
    ax.set_position([0.11, 0.12, 0.62, 0.74])
    tasks = sorted({p["task"] for p in ok})
    colours = {t: SERIES[i] if i < len(SERIES) else INK3 for i, t in enumerate(tasks)}
    lo = min(min(p["said_cm"] for p in ok), min(p["measured_cm"] for p in ok))
    hi = max(max(p["said_cm"] for p in ok), max(p["measured_cm"] for p in ok))
    pad = 0.08 * (hi - lo + 10)
    lim = (max(0.0, lo - pad), hi + pad)
    ax.plot(lim, lim, color=INK3, lw=1, ls="--", zorder=1)
    ax.annotate("said = measured", (lim[1], lim[1]), xytext=(-4, -12), textcoords="offset points", ha="right",
                fontsize=8.5, color=INK2)
    for task in tasks:
        ps = [p for p in ok if p["task"] == task]
        ax.scatter([p["said_cm"] for p in ps], [p["measured_cm"] for p in ps], s=48, color=colours[task],
                   edgecolors=SURFACE, linewidths=1.5, zorder=3, label=task)
    if len(ok) <= 15:
        for p in ok:
            ax.annotate(p["person"], (p["said_cm"], p["measured_cm"]), xytext=(5, 4), textcoords="offset points",
                        fontsize=8, color=INK2)
    from matplotlib.ticker import MaxNLocator

    ax.set_xlim(lim)
    ax.set_ylim(lim)
    ax.set_aspect("equal", adjustable="box")
    for axis in (ax.xaxis, ax.yaxis):
        axis.set_major_locator(MaxNLocator(nbins=6, integer=True))
    ax.set_xlabel("Said: distance the person reports (cm)", color=INK2, fontsize=9.5)
    ax.set_ylabel("Measured by Nayan Mitra (cm)", color=INK2, fontsize=9.5)
    s = said_stats(ok)
    fig.text(0.11, 0.94, "Said vs measured working distance", fontsize=12, fontweight="bold", color=INK)
    fig.text(0.11, 0.9, f"Pilot · {s['n']} task(s) from {s['people']} {'person' if s['people'] == 1 else 'people'}"
             f" · points below the line: closer than they said", fontsize=9, color=INK2)
    if len(tasks) > 1:
        ax.legend(loc="upper left", bbox_to_anchor=(1.02, 0.4), frameon=False, fontsize=8.5, labelcolor=INK2,
                  title="task", title_fontsize=8.5)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    fig.savefig(path, facecolor=SURFACE)
    return path


# --------------------------------------------------------------------------
# Report
# --------------------------------------------------------------------------

def _f(x: float, spec: str = "+.2f") -> str:
    return format(x, spec) if x is not None and math.isfinite(x) else "—"


def build_summary(rows: Sequence[dict], pairs: Sequence[dict]) -> dict:
    summary = {"people_validation": sorted({r["person"] for r in rows}), "kinds": {}, "said": said_stats(pairs)}
    for kind in KINDS:
        rs = [r for r in rows if r["kind"] == kind]
        summary["kinds"][kind] = {
            "agreement": agreement([r["measured"] for r in rs], [r["true"] for r in rs]),
            "repeatability": repeatability(rs),
            "per_target": per_target(rs),
            "people": len({r["person"] for r in rs}),
        }
    return summary


def sample_size_line(summary: dict) -> str:
    people = sorted(set(summary["people_validation"]))
    nd = summary["kinds"]["distance"]["agreement"]["n"]
    na = summary["kinds"]["drop_angle"]["agreement"]["n"]
    ns = summary["said"]["n"]
    if nd + na + ns == 0:
        return ("**Pilot study — no validation data collected yet.** No accuracy can be claimed until "
                "tools/validate.py has been run on real people.")
    who =f"{len(people)} {'person' if len(people) == 1 else 'people'}"
    if people == ["unknown"]:
        who = "an unrecorded number of people (CSV without person codes)"
    return (f"**Pilot study.** Sample: {who} for the tape-measure checks "
            f"({nd} distance and {na} angle measurements) and {summary['said']['people']} "
            f"{'person' if summary['said']['people'] == 1 else 'people'} ({ns} tasks) for said-vs-measured. "
            f"This is far too small for clinical accuracy claims; the numbers describe this pilot only, "
            f"on one laptop camera.")


def write_markdown(summary: dict, figures: Dict[str, Optional[str]], out_dir: str, sources: Sequence[str]) -> str:
    L: List[str] = ["# Nayan Mitra — pilot validation report", "",
                    f"Generated {time.strftime('%Y-%m-%d %H:%M')} by `tools/make_report.py`.", "",
                    sample_size_line(summary), "",
                    "Reference values: tape-measured camera-to-eye distance; expected downgaze angle = atan(camera drop / "
                    "horizontal distance) with the head level (protocol in `tools/validate.py`).", ""]
    for kind, info in KINDS.items():
        k = summary["kinds"][kind]
        a, rep, unit = k["agreement"], k["repeatability"], info["unit"]
        L += [f"## {info['title']}", ""]
        if a["n"] == 0:
            L += ["No measurements yet.", ""]
            continue
        L += ["| n | people | mean error (bias) [95 % CI] | SD of error | 95 % limits of agreement [± CI] | mean abs error | mean abs % error |",
              "|---|---|---|---|---|---|---|",
              f"| {a['n']} | {k['people']} | {_f(a['bias'])} {unit} [±{_f(a['bias_ci'], '.2f')}] | {_f(a['sd'], '.2f')} | "
              f"{_f(a['loa_low'])} to {_f(a['loa_high'])} {unit} [±{_f(a['loa_ci'], '.2f')}] | {_f(a['mae'], '.2f')} {unit} | "
              f"{_f(a['mape'], '.1f')} % |", ""]
        if figures.get(kind):
            L += [f"![{info['title']}]({os.path.basename(figures[kind])})", ""]
        L += ["| reference | n | people | mean measured | mean error | mean abs error | repeat SD (same person) |",
              "|---|---|---|---|---|---|---|"]
        for t in k["per_target"]:
            L.append(f"| {t['target']:g} {unit} | {t['n']} | {t['people']} | {t['mean_measured']:.2f} | "
                     f"{_f(t['mean_error'])} | {t['mean_abs_error']:.2f} | {_f(t['repeat_sd'], '.2f')} |")
        L.append("")
        if rep["groups"]:
            reps_text = (f"{rep['repeats_min']}" if rep["repeats_min"] == rep["repeats_max"]
                         else f"{rep['repeats_min']}–{rep['repeats_max']}")
            L += [f"**Repeatability** (same person, same target, {reps_text} repeats; "
                  f"{rep['groups']} groups, {rep['people']} {'person' if rep['people'] == 1 else 'people'}): "
                  f"within-subject SD = {rep['sw']:.2f} {unit}; repeatability coefficient = {rep['rc']:.2f} {unit} "
                  f"(two repeats differ by less than this 95 % of the time).", ""]
        else:
            L += ["**Repeatability:** not available — needs repeats of the same person at the same target "
                  "(`tools/validate.py --person P01 --repeats 5`).", ""]
        if rep["groups"] or k["people"] < a["n"]:
            L += ["Note: measurements from the same person are not independent, so the limits of agreement above "
                  "(which treat every measurement as independent) are likely too narrow.", ""]
    s = summary["said"]
    L += ["## Said vs measured working distance", ""]
    if s["n"]:
        L += ["| tasks | people | mean (measured − said) | median measured/said | closer than said | further than said |",
              "|---|---|---|---|---|---|",
              f"| {s['n']} | {s['people']} | {_f(s['mean_diff'])} cm | {s['median_ratio']:.2f} | {s['closer_than_said']} | "
              f"{s['further_than_said']} |", ""]
        if figures.get("said"):
            L += [f"![Said vs measured]({os.path.basename(figures['said'])})", ""]
    else:
        L += ["No said-vs-measured pairs yet (fill `data/said_vs_measured.csv`, template in "
              "`tools/said_vs_measured_template.csv`).", ""]
    L += ["## Method notes", "",
          "- Limits of agreement: bias ± 1.96 SD of the differences (Bland & Altman 1986); the CI of each limit is "
          "approximate (± t·√(3·SD²/n)).",
          "- Repeatability coefficient = 2.77 × within-subject SD (= 1.96·√2·Sw; Bland & Altman, BMJ 1996).",
          "- Bland-Altman x axis: mean of measured and reference.",
          "- Distance accuracy also depends on the assumed 11.7 mm iris diameter (see HANDOFF.md); a person whose iris "
          "differs from it shows a proportional bias.",
          "", "Inputs: " + (", ".join(f"`{x}`" for x in sources) if sources else "none"), ""]
    path = os.path.join(out_dir, "report.md")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(L))
    return path


def make_report(csv_paths: Sequence[str], said_path: str, sessions_dir: str, out_dir: str) -> dict:
    rows = load_validation(csv_paths)
    pairs = load_said(said_path, sessions_dir)
    os.makedirs(out_dir, exist_ok=True)
    figures = {kind: plot_bland_altman(rows, kind, os.path.join(out_dir, info["file"])) for kind, info in KINDS.items()}
    figures["said"] = plot_said(pairs, os.path.join(out_dir, "said_vs_measured.png"))
    summary = build_summary(rows, pairs)
    sources = [os.path.basename(p) for p in sorted(csv_paths)] + ([os.path.basename(said_path)] if pairs else [])
    report = write_markdown(summary, figures, out_dir, sources)
    summary_path = os.path.join(out_dir, "summary.json")
    with open(summary_path, "w", encoding="utf-8") as fh:
        json.dump({"sample": sample_size_line(summary), **summary, "said_pairs": pairs}, fh, indent=2,
                  default=lambda x: None if isinstance(x, float) and not math.isfinite(x) else x)
    return {"report": report, "summary": summary_path, "figures": figures, "rows": len(rows), "pairs": len(pairs),
            "summary_data": summary}


def main() -> None:
    from core.camera import default_data_dir

    data = default_data_dir()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--csv", default=os.path.join(data, "validation_*.csv"), help="glob of validate.py CSVs")
    ap.add_argument("--said", default=os.path.join(data, "said_vs_measured.csv"), help="said-vs-measured CSV")
    ap.add_argument("--sessions", default=data, help="folder with the saved session JSONs")
    ap.add_argument("--out", default=os.path.join(data, "validation_report"), help="output folder")
    args = ap.parse_args()
    paths = sorted(glob.glob(args.csv))
    res = make_report(paths, args.said, args.sessions, args.out)
    print(sample_size_line(res["summary_data"]).replace("**", ""))
    for kind, info in KINDS.items():
        a = res["summary_data"]["kinds"][kind]["agreement"]
        rep = res["summary_data"]["kinds"][kind]["repeatability"]
        if a["n"]:
            print(f"{info['title']}: n={a['n']} bias {_f(a['bias'])} {info['unit']}, LoA {_f(a['loa_low'])}..{_f(a['loa_high'])}, "
                  f"MAE {_f(a['mae'], '.2f')}, repeatability coeff {_f(rep['rc'], '.2f')}")
    print(f"Report: {res['report']}")


if __name__ == "__main__":
    main()
