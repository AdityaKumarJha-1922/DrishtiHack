"""Paths and behaviour constants of the patient app.

Visual style (colours, fonts, sizes) lives in app/ui/theme.py, not here.
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEMO_SESSION = ROOT / "app" / "demo" / "demo_session.json"

#: Steps shown in the step bar: language, camera, look, tasks, focus, result.
STEPS = 6
#: A far-point trial must start closer than this (live mode), so it has room to move back.
FAR_START_MAX_CM = 55.0
#: The A4 sheet is accepted when this many consecutive detections agree within this spread.
A4_STABLE_FRAMES = 20
A4_STABLE_SPREAD = 0.015
#: Result screen returns to the language screen after this long without a touch or key (kiosk use).
IDLE_RESET_S = 180.0
