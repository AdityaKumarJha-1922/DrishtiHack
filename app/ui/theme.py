"""Visual design tokens of the patient app: colours, fonts and button styles.

All sizes elsewhere are multiples of ``NayanApp.base`` (the base text size in
pixels, ``round(screen_height / 34)``, at least 16), so the UI scales with the
screen. See docs/UI_PLAN.md "Design tokens" for the full spec.
"""
from __future__ import annotations

import sys

# High-contrast palette: white on black, yellow main action, green/red states.
BG = "#000000"        # screen background
FG = "#FFFFFF"        # main text
MUTED = "#C8C8C8"     # secondary text, idle borders
PANEL = "#1E1E1E"     # tiles, live-view background, text boxes
YELLOW = "#FFD400"    # main action
GREEN = "#00C853"     # ok / done / good position
RED = "#FF3B30"       # stop / error / bad position
BLUE = "#4FC3F7"      # reserved accent
HELPER = "#1565C0"     # helper-only screens: bands, panels, buttons
DARK = "#000000"      # text on light buttons
SECONDARY = "#333333" # secondary button background

UI_FONT = "Helvetica Neue" if sys.platform == "darwin" else "Segoe UI"
MONO_FONT = "Menlo" if sys.platform == "darwin" else "Consolas"

#: Button kind -> (background, text colour).
BUTTON_COLOURS = {
    "primary": (YELLOW, DARK),
    "secondary": (SECONDARY, FG),
    "stop": (RED, FG),
    "ok": (GREEN, DARK),
    "helper": (HELPER, FG),
}


def base_size(screen_height: int) -> int:
    """Base text size in pixels for a screen height."""
    return max(16, round(screen_height / 34))
