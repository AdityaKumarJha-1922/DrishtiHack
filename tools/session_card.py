"""Render the report (lens map, dioptre strip, card PNGs and SMS line) for a session.

Run from the repo root:

    .venv\\Scripts\\python.exe tools\\session_card.py
    .venv\\Scripts\\python.exe tools\\session_card.py data\\session_20261117_140211.json --lens-height 30 --fitting-height 18

Default input is the newest data/session_*.json. Output goes next to it as
<session name>_lens_map.png, _strip.png, _card.png and _sms.txt.
"""
from __future__ import annotations

import argparse
import glob
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from core.camera import default_data_dir  # noqa: E402
from core.report import FrameSpec, parse_sms, write_report  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("session", nargs="?", default="", help="session JSON (default: newest in data/)")
    ap.add_argument("--lens-width", type=float, default=FrameSpec.lens_width_mm, help="lens box width, mm")
    ap.add_argument("--lens-height", type=float, default=FrameSpec.lens_height_mm, help="lens box height, mm")
    ap.add_argument("--bridge", type=float, default=FrameSpec.bridge_mm, help="bridge width, mm")
    ap.add_argument("--fitting-height", type=float, default=None,
                    help="pupil height above the lens bottom, mm (default: lens centre)")
    ap.add_argument("--out", default="", help="output folder (default: next to the session file)")
    args = ap.parse_args()

    path = args.session
    if not path:
        files = sorted(glob.glob(os.path.join(default_data_dir(), "session_*.json")))
        if not files:
            sys.exit("No data/session_*.json found. Capture tasks in tools/live_demo.py and press S first.")
        path = files[-1]
    frame = FrameSpec(args.lens_width, args.lens_height, args.bridge, args.fitting_height)
    stem = os.path.splitext(os.path.basename(path))[0]
    paths = write_report(path, args.out or os.path.dirname(os.path.abspath(path)), stem, frame)
    with open(paths["sms"], encoding="utf-8") as fh:
        sms = fh.read().strip()
    print(f"Session : {path}")
    for key in ("lens_map", "strip", "card"):
        print(f"{key:9s}: {paths[key]}")
    print(f"SMS ({len(sms)} chars): {sms}")
    print(f"Parsed  : {parse_sms(sms)}")


if __name__ == "__main__":
    main()
