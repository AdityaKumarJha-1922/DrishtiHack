"""tools/make_report.py: statistics on known numbers, inputs, and outputs (SYNTHETIC data only)."""
from __future__ import annotations

import csv
import importlib.util
import json
import math
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("make_report_tool", ROOT / "tools" / "make_report.py")
MR = importlib.util.module_from_spec(spec)
spec.loader.exec_module(MR)
DEMO = ROOT / "app" / "demo" / "demo_session.json"


def write_csv(path, rows, fields=None):
    fields = fields or list(rows[0].keys())
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    return str(path)


def validation_rows(person, offsets, targets=(30, 40, 50), kind="distance"):
    """One row per (repeat, target): measured = target + offsets[repeat]."""
    return [{"person": person, "repeat": rep + 1, "kind": kind, "unit": "cm", "true": t, "measured": t + off}
            for rep, off in enumerate(offsets) for t in targets]


def test_agreement_known_values():
    a = MR.agreement([11, 12, 13, 14], [10, 10, 10, 10])
    assert a["n"] == 4 and a["bias"] == pytest.approx(2.5)
    sd = np.std([1, 2, 3, 4], ddof=1)
    assert a["sd"] == pytest.approx(sd)
    assert a["loa_low"] == pytest.approx(2.5 - 1.96 * sd) and a["loa_high"] == pytest.approx(2.5 + 1.96 * sd)
    assert a["mae"] == pytest.approx(2.5) and a["mape"] == pytest.approx(25.0)
    assert a["bias_ci"] == pytest.approx(3.182446 * sd / 2, rel=1e-4)        # t(0.975, 3)
    one = MR.agreement([5], [4])
    assert one["bias"] == 1 and math.isnan(one["sd"]) and math.isnan(MR.agreement([], [])["bias"])


def test_repeatability_known_values():
    rows = validation_rows("P01", [0.0, 1.0, 2.0, 3.0, 4.0], targets=(40,)) + \
           validation_rows("P02", [0.0, 0.0, 0.0, 0.0, 0.0], targets=(40,))
    r = MR.repeatability(rows)
    sw = math.sqrt((np.var([0, 1, 2, 3, 4], ddof=1) + 0.0) / 2)
    assert r["groups"] == 2 and r["people"] == 2 and r["measurements"] == 10
    assert r["sw"] == pytest.approx(sw) and r["rc"] == pytest.approx(2.77 * sw)
    assert r["repeats_min"] == r["repeats_max"] == 5
    assert MR.repeatability(validation_rows("P01", [1.0], targets=(40,)))["groups"] == 0   # no repeats


def test_per_target_and_old_csv_without_person(tmp_path):
    old = write_csv(tmp_path / "validation_20261101_120000.csv",
                    [{"kind": "distance", "unit": "cm", "true": 30, "measured": 31, "error": 1},
                     {"kind": "drop_angle", "unit": "deg", "true": 14.0, "measured": 15.5, "error": 1.5},
                     {"kind": "distance", "unit": "cm", "true": "x", "measured": 1}])          # bad row skipped
    rows = MR.load_validation([old])
    assert [(r["kind"], r["person"], r["repeat"]) for r in rows] == [("distance", "unknown", 1), ("drop_angle", "unknown", 1)]
    t = MR.per_target(rows)
    assert {x["target"] for x in t} == {30.0, 14.0}


def test_said_vs_measured_from_session_and_direct(tmp_path):
    said = write_csv(tmp_path / "said.csv", [
        {"person": "P01", "task": "reading", "said_cm": 30, "session": DEMO.name, "measured_cm": ""},
        {"person": "P02", "task": "reading", "said_cm": 40, "session": "", "measured_cm": 33},
        {"person": "P03", "task": "sewing", "said_cm": 25, "session": "missing.json", "measured_cm": ""},
    ])
    pairs = MR.load_said(said, str(DEMO.parent))
    from core.capture import Session
    reading = next(t for t in Session.load(str(DEMO)).tasks if t.name == "reading")
    assert pairs[0]["measured_cm"] == pytest.approx(reading.median("distance_mm") / 10)
    assert pairs[1]["measured_cm"] == 33 and "not found" in pairs[2]["note"]
    s = MR.said_stats(pairs)
    assert s["n"] == 2 and s["people"] == 2
    assert s["mean_diff"] == pytest.approx(((pairs[0]["measured_cm"] - 30) + (33 - 40)) / 2)


def test_full_report_states_pilot_and_sample_size(tmp_path):
    rng = np.random.default_rng(1)
    a = write_csv(tmp_path / "validation_P01_1.csv",
                  validation_rows("P01", list(rng.normal(0.5, 0.4, 5))) +
                  validation_rows("P01", list(rng.normal(1.0, 0.5, 5)), targets=(0.0, 14.0, 26.6), kind="drop_angle"))
    b = write_csv(tmp_path / "validation_P02_1.csv", validation_rows("P02", [1.0], targets=(30, 50)))
    said = write_csv(tmp_path / "said.csv", [{"person": "P01", "task": "reading", "said_cm": 30, "session": "",
                                              "measured_cm": 37.4}])
    out = tmp_path / "report"
    res = MR.make_report([a, b], said, str(tmp_path), str(out))
    text = Path(res["report"]).read_text(encoding="utf-8")
    assert "Pilot study" in text and "2 people" in text and "17 distance and 15 angle measurements" in text
    assert "too small for clinical accuracy claims" in text
    assert "repeatability coefficient" in text and "not independent" in text
    for name in ("distance_bland_altman.png", "angle_bland_altman.png", "said_vs_measured.png"):
        with Image.open(out / name) as im:
            assert im.width == 1200
        assert f"]({name})" in text
    summary = json.loads(Path(res["summary"]).read_text(encoding="utf-8"))
    assert summary["kinds"]["distance"]["repeatability"]["groups"] == 3        # P01 x 3 targets with 5 repeats
    assert summary["kinds"]["distance"]["agreement"]["n"] == 17


def test_empty_inputs(tmp_path):
    res = MR.make_report([], "", str(tmp_path), str(tmp_path / "r"))
    text = Path(res["report"]).read_text(encoding="utf-8")
    assert "no validation data collected yet" in text and "No measurements yet" in text and "No said-vs-measured pairs" in text
    assert res["figures"] == {"distance": None, "drop_angle": None, "said": None}
