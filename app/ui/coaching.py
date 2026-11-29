"""Live-view coaching: the one plain hint to show for a camera frame (pure, no Tk).

``coaching_hint(frame, target_cm)`` returns a translation key such as
``"hint_closer"``, or ``None`` when the frame is fine. Only one hint is shown at a
time, the most important first: no face → too dark → head turned → face off
centre → too near / too far → eyes closed → moving.

The thresholds are ENGINEERING defaults for this webcam UI, not clinical values.
"""
from __future__ import annotations

import math
from typing import Optional, Tuple

from app.worker import LiveFrame

#: Mean grey level (0-255) of the face area below which we ask for more light.
DARK_LEVEL = 60.0
#: The face centre should lie inside this part of the frame (fractions of width / height).
CENTRE_X = (0.25, 0.75)
CENTRE_Y = (0.15, 0.70)
#: Distance range for the zero-reference step (cm): iris sizing works best around 50 cm.
REFERENCE_RANGE_CM = (35.0, 75.0)

HINT_KEYS = ("hint_face", "hint_light", "hint_turn", "hint_center", "hint_back", "hint_closer", "hint_eyes",
             "hint_still")


def coaching_hint(lf: LiveFrame, target_cm: Optional[Tuple[float, float]] = None) -> Optional[str]:
    """Translation key of the hint for this frame, or None when it is fine.

    Args:
        lf: the live frame.
        target_cm: (nearest, farthest) wanted distance; None = any distance is fine.
    """
    if not lf.found:
        return "hint_face"
    if math.isfinite(lf.brightness) and lf.brightness < DARK_LEVEL:
        return "hint_light"
    if lf.reason == "head_yaw":
        return "hint_turn"
    if lf.face_box is not None:
        w, h = lf.size
        x0, y0, x1, y1 = lf.face_box
        cx, cy = (x0 + x1) / 2 / w, (y0 + y1) / 2 / h
        if not (CENTRE_X[0] <= cx <= CENTRE_X[1] and CENTRE_Y[0] <= cy <= CENTRE_Y[1]):
            return "hint_center"
    if target_cm is not None and math.isfinite(lf.distance_cm):
        if lf.distance_cm < target_cm[0]:
            return "hint_back"
        if lf.distance_cm > target_cm[1]:
            return "hint_closer"
    if lf.reason == "blink":
        return "hint_eyes"
    if lf.reason == "blur":
        return "hint_still"
    return None
