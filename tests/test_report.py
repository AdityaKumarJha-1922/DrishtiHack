"""Report: SMS round trip, flags, gaps, picture orientation and PNG output (no camera)."""
from __future__ import annotations

import math

import numpy as np
import pytest
from PIL import Image

from core import report as R
from core.capture import Session, TaskResult
from core.focus_tests import PointTrial, build_focus_profile, write_to_session
from tests.synthetic import make_camera


def make_task(name, cm, down, drop, nasal=2.0, n=60, spread=0.6, ok=True, seed=0):
    """TaskResult with realistic stats and per-frame lens points."""
    if not ok:
        return TaskResult(name=name, ok=False, failure_reason="only 10/50 frames valid; main cause: blink (40 frames)")
    rng = np.random.default_rng(seed)
    pts = {e: np.column_stack([nasal + rng.normal(0, spread, n), drop + rng.normal(0, spread, n)]).round(3).tolist()
           for e in ("R", "L")}

    def st(v):
        return {"median": v, "q1": v, "q3": v, "iqr": 0.0}

    stats = {"distance_mm": st(cm * 10.0), "demand_D": st(100.0 / cm), "vertical_deg": st(down),
             "R_lens_drop_mm": st(drop), "L_lens_drop_mm": st(drop),
             "R_lens_nasal_mm": st(nasal), "L_lens_nasal_mm": st(nasal)}
    return TaskResult(name=name, ok=True, n_frames=n, n_valid=n, valid_fraction=1.0, stats=stats, lens_points=pts)


def stops(*cm):
    return [PointTrial("stop", c * 10.0, "key") for c in cm]


CLEAR = [PointTrial("limit", 700.0, "auto")] * 3


def session_with(tasks, near=None, far=None):
    s = Session(camera=make_camera(), tasks=list(tasks))
    if near is not None or far is not None:
        write_to_session(s, build_focus_profile(near or [], far or [], s.tasks))
    return s


@pytest.fixture
def presbyope():
    tasks = [make_task("reading", 40, 22, 10.3), make_task("sewing", 30, 26, 12.4, seed=1),
             make_task("counter", 65, 8, 3.6, nasal=1.0, seed=2), make_task("phone", 0, 0, 0, ok=False)]
    return session_with(tasks, near=stops(45, 48, 50), far=CLEAR)


# ---------------------------------------------------------------- SMS

def test_sms_round_trip_dicts():
    cases = [
        {"v": 1, "near": {"status": "measured", "cm": 48}, "far": {"status": "clear", "cm": None},
         "tasks": [{"name": "reading", "cm": 40, "down_deg": 22, "drop_mm": 10, "add": 1.25, "add_min": False},
                   {"name": "sewing", "cm": 30, "down_deg": 26, "drop_mm": 12, "add": 3.5, "add_min": False}],
         "omitted_tasks": 0, "flags": ["FS"]},
        {"v": 1, "near": {"status": "beyond", "cm": None}, "far": {"status": "blur", "cm": 52},
         "tasks": [{"name": "x1", "cm": None, "down_deg": -4, "drop_mm": -2, "add": 0.0, "add_min": True},
                   {"name": "t", "cm": 25, "down_deg": None, "drop_mm": None, "add": None, "add_min": False}],
         "omitted_tasks": 3, "flags": ["FS", "SS", "NB"]},
        {"v": 1, "near": {"status": "not_done", "cm": None}, "far": {"status": "not_done", "cm": None},
         "tasks": [], "omitted_tasks": 0, "flags": []},
    ]
    for fields in cases:
        text = R.format_sms(fields)
        assert R.parse_sms(text) == fields
        assert R.format_sms(R.parse_sms(text)) == text
        assert len(text) <= 160 and R.is_gsm7(text)


def test_sms_example_from_docs_parses():
    d = R.parse_sms("NM1;NP=48;FP=>70;T=reading:40,22,10,1.25/sewing:30,25,12,1.75;F=FS;NOT RX")
    assert d["near"] == {"status": "measured", "cm": 48} and d["far"]["status"] == "clear"
    assert [t["name"] for t in d["tasks"]] == ["reading", "sewing"] and d["tasks"][1]["add"] == 1.75
    assert d["flags"] == ["FS"]


def test_sms_from_session(presbyope):
    text = R.build_sms(presbyope)
    assert text.startswith("NM1;") and text.endswith(";NOT RX")
    assert len(text) <= 160 and R.is_gsm7(text)
    d = R.parse_sms(text)
    assert d["near"] == {"status": "measured", "cm": 48}
    assert d["far"] == {"status": "clear", "cm": None}
    reading = d["tasks"][0]
    # add = 2.50 - (0 + 2.083 / 2) = 1.458 -> 1.50
    assert reading == {"name": "reading", "cm": 40, "down_deg": 22, "drop_mm": 10, "add": 1.5, "add_min": False}
    assert [t["name"] for t in d["tasks"]] == ["reading", "sewing", "counter"]   # failed task left out
    assert d["tasks"][2]["add"] == 0.5          # 65 cm: 1.538 - 1.042 = 0.497 -> 0.50
    assert R.format_sms(d) == text


def test_sms_fits_with_many_long_tasks():
    tasks = [make_task(f"Embroidery Work {i}", 30 + i, 20, 10, seed=i) for i in range(12)]
    s = session_with(tasks, near=stops(70, 70, 70), far=stops(40, 41, 42))
    text = R.build_sms(s)
    d = R.parse_sms(text)
    assert len(text) <= 160 and R.is_gsm7(text)
    assert d["omitted_tasks"] + len(d["tasks"]) == 12 and d["omitted_tasks"] > 0
    assert all(len(t["name"]) <= 8 for t in d["tasks"])
    assert d["near"]["status"] == "beyond" and d["far"] == {"status": "blur", "cm": 41}
    assert set(d["flags"]) == {"SS", "NB"}


def test_sms_minimum_add_marker():
    s = session_with([make_task("reading", 40, 22, 10)], near=stops(70, 72, 71), far=CLEAR)
    text = R.build_sms(s)
    assert "NP=>65" in text and ",>1.75;" in text
    t = R.parse_sms(text)["tasks"][0]
    assert t["add"] == 1.75 and t["add_min"] is True


@pytest.mark.parametrize("bad", [
    "", "NM2;NP=1;FP=2;T=-;F=-;NOT RX", "NM1;NP=1;FP=2;T=-;F=-", "NM1;NP=1;T=-;F=-;NOT RX",
    "NM1;NP=1;FP=2;T=Reading:1,2,3,4;F=-;NOT RX", "NM1;NP=1;FP=2;T=a:1,2,3;F=-;NOT RX",
    "NM1;NP=x;FP=2;T=-;F=-;NOT RX", "NM1;NP=1;FP=2;T=-;F=ZZ;NOT RX", "NM1;NP=1;NP=1;FP=2;T=-;F=-;NOT RX",
    "NM1;NP=1;FP=2;T=a:1,2,3,abc;F=-;NOT RX",
])
def test_sms_parser_rejects_malformed(bad):
    with pytest.raises(ValueError):
        R.parse_sms(bad)


def test_sms_name_sanitising():
    assert R.sms_name("Shop Counter!") == "shopcoun"
    assert R.sms_name("घर") == "task"


# ---------------------------------------------------------------- geometry, flags, gaps

def test_front_view_orientation():
    g = R.lens_geometry(R.FrameSpec(lens_width_mm=50, bridge_mm=18), {"R": 32.0, "L": 31.0})
    assert g["R"].cx < 0 < g["L"].cx                       # wearer's right lens on the picture left
    assert g["R"].pupil_x == -32.0 and g["L"].pupil_x == 31.0 and g["R"].pd_from_session
    xr, yr = R.to_picture(g["R"], 3.0, 10.0)
    xl, yl = R.to_picture(g["L"], 3.0, 10.0)
    assert xr == pytest.approx(-29.0) and xl == pytest.approx(28.0)   # nasal = toward the bridge
    assert yr == yl == pytest.approx(-10.0)                            # drop = down
    assert g["R"].y0 == pytest.approx(-17.5)                           # pupil at the box centre by default


def test_pd_fallback_to_box_centre():
    g = R.lens_geometry(R.FrameSpec(), {"R": 5.0})        # inside the bridge: implausible
    assert g["R"].pupil_x == g["R"].cx and not g["R"].pd_from_session
    assert g["L"].pupil_x == g["L"].cx


def test_frame_spec_validation():
    with pytest.raises(ValueError):
        R.FrameSpec(lens_height_mm=30, fitting_height_mm=31)
    assert R.FrameSpec(lens_height_mm=30, fitting_height_mm=20).pupil_height_mm == 20


def test_frame_too_shallow_flag(presbyope):
    deep = R.build_report_data(presbyope, R.FrameSpec(lens_height_mm=40))
    assert "FS" not in {f.code for f in deep.flags}
    shallow = R.build_report_data(presbyope, R.FrameSpec(lens_height_mm=24))
    fs = [f for f in shallow.flags if f.code == "FS"]
    assert len(fs) == 1 and "sewing" in fs[0].text and "12.0 mm" in fs[0].text
    assert fs[0].severity == "serious" and shallow.flags[0].code == "FS"   # serious flags first


def test_flags_short_sight_and_beyond_arm(presbyope):
    s = session_with([make_task("reading", 40, 22, 10)], near=stops(70, 72, 68), far=stops(50, 52, 55))
    codes = {f.code for f in R.build_report_data(s).flags}
    assert {"SS", "NB"} <= codes
    plain = {f.code for f in R.build_report_data(presbyope).flags}
    assert not {"SS", "NB"} & plain and "XT" in plain        # failed task reported as info


def test_no_focus_tests_flag_and_no_adds():
    data = R.build_report_data(session_with([make_task("reading", 40, 22, 10)]))
    assert [f.code for f in data.flags] == ["FT"]
    assert math.isnan(data.rows[0].add_D) and math.isnan(data.near_D)


def test_gaps(presbyope):
    data = R.build_report_data(presbyope)          # near point 48 cm = 2.08 D, far = 0
    gaps = {r.name: r.gap_span for r in data.rows}
    assert gaps["counter"] is None
    # point_D is stored rounded to 3 decimals in the session notes
    assert gaps["reading"] == pytest.approx((100 / 48, 2.5), abs=1e-3)
    assert gaps["sewing"] == pytest.approx((100 / 48, 100 / 30), abs=1e-3)
    myope = R.build_report_data(session_with([make_task("counter", 65, 8, 3.6)], near=stops(12, 12, 12),
                                             far=stops(40, 40, 40)))
    assert myope.rows[0].gap_span == pytest.approx((100 / 65, 2.5))   # too far: below the far point


def test_inconsistent_focus_tests_give_no_gaps():
    s = session_with([make_task("reading", 40, 22, 10)], near=stops(70, 70, 70), far=stops(50, 52, 55))
    data = R.build_report_data(s)
    assert data.rows[0].gap_span is None and math.isnan(data.rows[0].add_D)
    assert "FI" in {f.code for f in data.flags}


def test_rows_match_adds_and_dedupe_names():
    tasks = [make_task("reading", 40, 22, 10), make_task("reading", 33, 25, 12, seed=3)]
    data = R.build_report_data(session_with(tasks, near=stops(50, 50, 50), far=CLEAR))
    assert [r.label for r in data.rows] == ["reading", "reading 2"]
    assert [r.add_D for r in data.rows] == pytest.approx([1.5, 2.0])
    assert data.rows[0].color != data.rows[1].color


# ---------------------------------------------------------------- PNG output

def test_pngs_are_1200_px_wide(presbyope, tmp_path):
    paths = R.write_report(presbyope, str(tmp_path), "t", R.FrameSpec(lens_height_mm=24))
    for key in ("lens_map", "strip", "card"):
        with Image.open(paths[key]) as im:
            assert im.width == R.PNG_WIDTH_PX and im.height > 300
    with open(paths["sms"], encoding="utf-8") as fh:
        assert R.parse_sms(fh.read().strip())["flags"] == ["FS"]


def test_empty_session_renders(tmp_path):
    s = session_with([])
    for fn in (R.save_lens_map, R.save_dioptre_strip, R.save_card):
        path = fn(s, str(tmp_path / f"{fn.__name__}.png"))
        with Image.open(path) as im:
            assert im.width == 1200
    assert R.build_sms(s) == "NM1;NP=?;FP=?;T=-;F=-;NOT RX"


def test_session_json_path_input(presbyope, tmp_path):
    path = presbyope.save(str(tmp_path))
    assert R.build_sms(path) == R.build_sms(presbyope)


def test_footer_text():
    assert R.FOOTER == "Pre-consultation profile. Not a prescription."
