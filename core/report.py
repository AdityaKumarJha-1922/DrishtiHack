"""Report outputs: lens map, dioptre strip, summary card PNG and SMS line.

Input is a Module 1 ``Session`` (or its JSON path / dict) as documented in
HANDOFF.md, optionally carrying ``notes["focus_tests"]`` from
core/focus_tests.py. Nothing here measures anything; it only presents.

Every PNG carries the footer "Pre-consultation profile. Not a prescription."

Picture convention (lens map)
    FRONT VIEW, as the optometrist faces the wearer: the wearer's RIGHT lens
    is on the picture LEFT. Picture coordinates are millimetres, x to the
    picture right, y UP, origin at the middle of the bridge, pupils at y = 0.
    For both lenses "nasal" points toward the bridge, so
        right lens: x = pupil_x + nasal_mm      left lens: x = pupil_x - nasal_mm
        both:       y = -drop_mm
    The cross on each lens is the primary-gaze (straight-ahead) pupil position,
    i.e. lens point (0, 0).

Where the pupil sits in the frame (ASSUMPTIONS, all configurable in FrameSpec)
    * Horizontally: at the monocular PD taken from the session's person model
      (``person.distance.cor_offset_head[eye][0]``, centre of rotation relative
      to the mid-point of the outer eye corners). Falls back to the lens box
      centre if missing or outside the lens.
    * Vertically: ``fitting_height_mm`` above the lens bottom; default is the
      box centre. This is a display default, not a measurement - pass the
      patient's real frame and fitting height when known.
    * The default frame size (50 x 35 mm lens, 18 mm bridge) is only an example.

SMS format: see ``format_sms``.
"""
from __future__ import annotations

import json
import math
import os
import re
import textwrap
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple, Union

import numpy as np
from matplotlib import patheffects as pe
from matplotlib.figure import Figure
from matplotlib.lines import Line2D
from matplotlib.patches import FancyBboxPatch, Patch, Rectangle
from matplotlib.ticker import MultipleLocator

from .capture import Session, TaskResult
from .focus_tests import FAR_LIMIT_MM, NEAR_LIMIT_MM, TENTATIVE_LABEL, FocusProfile, read_from_session

FOOTER: str = "Pre-consultation profile. Not a prescription."

PNG_WIDTH_PX: int = 1200
DPI: int = 150
FIG_WIDTH_IN: float = PNG_WIDTH_PX / DPI

SMS_MAX_CHARS: int = 160

# Colours: the reference data-viz palette (light surface). Tasks take the
# categorical slots in session order and are always direct-labelled, so
# identity never depends on colour alone. Status colours are reserved for
# flags and gaps and always come with an icon or a text label.
SURFACE = "#fcfcfb"
INK = "#0b0b0b"
INK2 = "#52514e"
INK3 = "#8a8883"
CATEGORICAL = ("#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6", "#e34948")
STATUS = {"critical": "#d03b3b", "serious": "#ec835a", "warning": "#fab219", "info": "#c9c6be"}
BAND_CLEAR = "#dcd9d2"
BAND_COMFORT = "#aeaaa0"

#: Display-only smoothing of the per-frame lens points (not a measurement).
ZONE_KERNEL_MM: float = 0.8
#: Heat-zone contours enclose these fractions of the frames (outer, core).
ZONE_MASS: Tuple[float, float] = (0.90, 0.50)
#: The "lowest zone" is judged by this percentile of its per-frame drops.
ZONE_LOW_PERCENTILE: float = 90.0
FONT = "DejaVu Sans"


# --------------------------------------------------------------------------
# Data model
# --------------------------------------------------------------------------

@dataclass
class FrameSpec:
    """Spectacle frame used for the drawing and the depth check (mm).

    Attributes:
        lens_width_mm: horizontal lens box size ("A").
        lens_height_mm: vertical lens box size ("B").
        bridge_mm: distance between the lenses ("DBL").
        fitting_height_mm: pupil height above the lens bottom; None = B / 2
            (ASSUMPTION, see module docstring).
        corner_radius_mm: drawing only.
    """

    lens_width_mm: float = 50.0
    lens_height_mm: float = 35.0
    bridge_mm: float = 18.0
    fitting_height_mm: Optional[float] = None
    corner_radius_mm: float = 7.0

    def __post_init__(self) -> None:
        if min(self.lens_width_mm, self.lens_height_mm) <= 0 or self.bridge_mm < 0:
            raise ValueError("frame sizes must be positive")
        fh = self.pupil_height_mm
        if not 0 < fh < self.lens_height_mm:
            raise ValueError("fitting height must lie inside the lens height")

    @property
    def pupil_height_mm(self) -> float:
        """Room below the pupil: the deepest drop that still lands on the lens."""
        return self.lens_height_mm / 2.0 if self.fitting_height_mm is None else float(self.fitting_height_mm)


@dataclass
class LensGeometry:
    """One lens in picture coordinates (mm, x right, y up)."""

    eye: str
    x0: float
    y0: float
    width: float
    height: float
    pupil_x: float
    nasal_sign: float  # +1: nasal is picture-right (right lens), -1 (left lens)
    pd_from_session: bool

    @property
    def x1(self) -> float:
        return self.x0 + self.width

    @property
    def y1(self) -> float:
        return self.y0 + self.height

    @property
    def cx(self) -> float:
        return self.x0 + self.width / 2.0


def lens_geometry(frame: FrameSpec, mono_pd: Optional[Dict[str, float]] = None) -> Dict[str, LensGeometry]:
    """Lens boxes and pupil crosses for the front view (right lens on the left)."""
    out = {}
    for eye, side in (("R", -1.0), ("L", 1.0)):
        cx = side * (frame.bridge_mm / 2.0 + frame.lens_width_mm / 2.0)
        pupil_x, from_session = cx, False
        pd = (mono_pd or {}).get(eye)
        if pd is not None and frame.bridge_mm / 2.0 < pd < frame.bridge_mm / 2.0 + frame.lens_width_mm:
            pupil_x, from_session = side * pd, True
        out[eye] = LensGeometry(
            eye=eye, x0=cx - frame.lens_width_mm / 2.0, y0=-frame.pupil_height_mm,
            width=frame.lens_width_mm, height=frame.lens_height_mm,
            pupil_x=pupil_x, nasal_sign=-side, pd_from_session=from_session,
        )
    return out


def to_picture(geom: LensGeometry, nasal_mm, drop_mm) -> Tuple[np.ndarray, np.ndarray]:
    """Lens point(s) (nasal+, drop+) -> picture (x, y) for this lens."""
    return geom.pupil_x + geom.nasal_sign * np.asarray(nasal_mm, float), -np.asarray(drop_mm, float)


@dataclass
class TaskRow:
    """One captured (ok) task, ready to draw."""

    name: str
    label: str
    color: Optional[str]
    distance_cm: float
    demand_D: float
    down_deg: float
    drop_mm: float
    add_D: float = float("nan")
    add_is_minimum: bool = False
    add_note: str = ""
    points: Dict[str, np.ndarray] = field(default_factory=dict)  # eye -> (N, 2) [nasal, drop]
    zone_low_mm: float = float("nan")
    gap_D: float = 0.0
    gap_span: Optional[Tuple[float, float]] = None  # dioptre interval drawn in red


@dataclass
class Flag:
    """A card flag. ``code`` FS/SS/NB also go into the SMS."""

    code: str
    severity: str  # "serious" | "warning" | "info"
    text: str


@dataclass
class ReportData:
    """Everything the drawings need, derived once from a Session."""

    created: str
    frame: FrameSpec
    geometry: Dict[str, LensGeometry]
    rows: List[TaskRow]
    focus: Optional[FocusProfile]
    flags: List[Flag]
    hidden_tasks: int = 0  # ok tasks beyond the 8 colour slots (not drawn on the map)

    @property
    def near_D(self) -> float:
        return self.focus.near.point_D if self.focus else float("nan")

    @property
    def far_D(self) -> float:
        return self.focus.far.point_D if self.focus else float("nan")


def load_session(source: Union[str, dict, Session]) -> Session:
    """Accept a Session, its JSON dict, or a path to a session JSON file."""
    if isinstance(source, Session):
        return source
    if isinstance(source, dict):
        return Session.from_dict(source)
    return Session.load(str(source))


def mono_pd_from_session(session: Session) -> Optional[Dict[str, float]]:
    """Monocular PDs (mm) from the person model, or None before calibration."""
    if session.person is None:
        return None
    off = session.person.distance.cor_offset_head
    return {e: abs(float(off[e][0])) for e in ("R", "L") if e in off}


def _mean(values: Sequence[float]) -> float:
    v = [x for x in values if x is not None and math.isfinite(x)]
    return float(np.mean(v)) if v else float("nan")


def _points(task: TaskResult, eye: str) -> np.ndarray:
    p = np.asarray(task.lens_points.get(eye, []) or [], dtype=float).reshape(-1, 2)
    return p[np.all(np.isfinite(p), axis=1)]


def build_report_data(source: Union[str, dict, Session], frame: Optional[FrameSpec] = None) -> ReportData:
    """Collect rows, focus results, gaps and flags from a session."""
    session = load_session(source)
    frame = frame or FrameSpec()
    focus = read_from_session(session)
    adds = list(focus.task_adds) if focus else []
    rows: List[TaskRow] = []
    seen: Dict[str, int] = {}
    ok_tasks = [t for t in session.tasks if t.ok]
    for i, t in enumerate(ok_tasks):
        seen[t.name] = seen.get(t.name, 0) + 1
        label = t.name if seen[t.name] == 1 else f"{t.name} {seen[t.name]}"
        match = next((a for a in adds if a.task == t.name), None)
        if match is not None:
            adds.remove(match)
        pts = {e: _points(t, e) for e in ("R", "L")}
        drops = np.concatenate([pts["R"][:, 1], pts["L"][:, 1]])
        rows.append(TaskRow(
            name=t.name, label=label,
            color=CATEGORICAL[i] if i < len(CATEGORICAL) else None,
            distance_cm=t.median("distance_mm") / 10.0,
            demand_D=t.median("demand_D"),
            down_deg=t.median("vertical_deg"),
            drop_mm=_mean([t.median("R_lens_drop_mm"), t.median("L_lens_drop_mm")]),
            add_D=match.add_D if match else float("nan"),
            add_is_minimum=bool(match.add_is_minimum) if match else False,
            add_note=match.note if match else "",
            points=pts,
            zone_low_mm=float(np.percentile(drops, ZONE_LOW_PERCENTILE)) if drops.size else float("nan"),
        ))

    data = ReportData(
        created=session.created, frame=frame,
        geometry=lens_geometry(frame, mono_pd_from_session(session)),
        rows=rows, focus=focus, flags=[],
        hidden_tasks=max(0, len(ok_tasks) - len(CATEGORICAL)),
    )
    _compute_gaps(data)
    data.flags = _compute_flags(data, [t for t in session.tasks if not t.ok])
    return data


def _compute_gaps(data: ReportData) -> None:
    """A gap is a task demand outside the clear range [far point, near point]."""
    near, far = data.near_D, data.far_D
    if math.isfinite(near) and math.isfinite(far) and near <= far:
        return  # inconsistent tests: no clear range, so no gaps (flagged instead)
    for r in data.rows:
        if not math.isfinite(r.demand_D):
            continue
        if math.isfinite(near) and r.demand_D > near:
            r.gap_D, r.gap_span = r.demand_D - near, (near, r.demand_D)
        elif math.isfinite(far) and r.demand_D < far:
            r.gap_D, r.gap_span = far - r.demand_D, (r.demand_D, far)


def _compute_flags(data: ReportData, failed: Sequence[TaskResult]) -> List[Flag]:
    flags: List[Flag] = []
    low = [r for r in data.rows if math.isfinite(r.zone_low_mm)]
    if low:
        lowest = max(low, key=lambda r: r.zone_low_mm)
        room = data.frame.pupil_height_mm
        if lowest.zone_low_mm > room:
            flags.append(Flag("FS", "serious",
                              f"Frame too shallow for the lowest zone: '{lowest.label}' reaches "
                              f"{lowest.zone_low_mm:.1f} mm below the pupil, this frame allows {room:.1f} mm"))
    if data.focus is not None:
        near, far = data.focus.near, data.focus.far
        if far.likely_short_sight:
            flags.append(Flag("SS", "serious",
                              f"Likely short sight: text blurred at {far.median_cm:.0f} cm "
                              f"when moving away (far point {far.point_D:.2f} D)"))
        if near.status == "beyond_arms_length":
            any_add = any(math.isfinite(r.add_D) for r in data.rows)
            flags.append(Flag("NB", "warning",
                              f"Near point beyond arm's length (further than {NEAR_LIMIT_MM / 10:.0f} cm)"
                              + ("; adds shown are minimums" if any_add else "")))
        if math.isfinite(near.point_D) and math.isfinite(far.point_D) and near.point_D <= far.point_D:
            flags.append(Flag("FI", "info", "Near point is not closer than the far point, so there is no clear "
                                            "range and no add: repeat the focus tests"))
        if near.status == "not_done" or far.status == "not_done":
            flags.append(Flag("FT", "info", "Focus tests incomplete: clear range and adds may be missing"))
    else:
        flags.append(Flag("FT", "info", "Focus tests not done: no clear range and no tentative add"))
    for t in failed:
        flags.append(Flag("XT", "info", f"Task '{t.name}' not captured: {t.failure_reason}"[:120]))
    if data.hidden_tasks:
        flags.append(Flag("XC", "info", f"{data.hidden_tasks} task(s) beyond 8 not drawn on the lens map"))
    order = {"serious": 0, "warning": 1, "info": 2}
    return sorted(flags, key=lambda f: order[f.severity])


# --------------------------------------------------------------------------
# Lens map
# --------------------------------------------------------------------------

LABEL_SPACE_MM = 32.0
LABEL_SEP_MM = 4.2


def _picture_points(row: TaskRow, geom: LensGeometry) -> np.ndarray:
    p = row.points.get(geom.eye)
    if p is None or len(p) == 0:
        return np.zeros((0, 2))
    x, y = to_picture(geom, p[:, 0], p[:, 1])
    return np.column_stack([x, y])


def _lens_extent(data: ReportData) -> Tuple[float, float, float, float]:
    g = data.geometry
    ymin = min(g["R"].y0, g["L"].y0)
    for r in data.rows:
        for geom in g.values():
            p = _picture_points(r, geom)
            if len(p):
                ymin = min(ymin, float(np.min(p[:, 1])) - 3 * ZONE_KERNEL_MM)
    return (g["R"].x0 - LABEL_SPACE_MM, g["L"].x1 + LABEL_SPACE_MM, ymin - 9.0, max(g["R"].y1, g["L"].y1) + 7.0)


def _density(pts: np.ndarray, xs: np.ndarray, ys: np.ndarray, sigma: float) -> np.ndarray:
    """Sum of isotropic Gaussians on a grid, (len(ys), len(xs))."""
    gx = np.exp(-0.5 * ((xs[:, None] - pts[None, :, 0]) / sigma) ** 2)
    gy = np.exp(-0.5 * ((ys[:, None] - pts[None, :, 1]) / sigma) ** 2)
    return gy @ gx.T


def _mass_level(dens: np.ndarray, mass: float) -> float:
    """Density threshold whose super-level set holds ``mass`` of the total."""
    v = np.sort(dens.ravel())[::-1]
    c = np.cumsum(v)
    c /= c[-1]
    return float(v[min(int(np.searchsorted(c, mass)), v.size - 1)])


def _draw_zone(ax, pts: np.ndarray, color: str) -> None:
    if len(pts) > 400:
        pts = pts[np.linspace(0, len(pts) - 1, 400).astype(int)]
    s = ZONE_KERNEL_MM
    xs = np.arange(pts[:, 0].min() - 4 * s, pts[:, 0].max() + 4 * s, 0.2)
    ys = np.arange(pts[:, 1].min() - 4 * s, pts[:, 1].max() + 4 * s, 0.2)
    dens = _density(pts, xs, ys, s)
    top = float(dens.max()) * 1.001
    outer, core = (_mass_level(dens, m) for m in ZONE_MASS)
    ax.contourf(xs, ys, dens, levels=[outer, top], colors=[color], alpha=0.28, zorder=3)
    ax.contourf(xs, ys, dens, levels=[core, top], colors=[color], alpha=0.45, zorder=3)
    ax.contour(xs, ys, dens, levels=[outer], colors=[color], linewidths=1.2, zorder=3)


def _spread_labels(desired: List[float], sep: float) -> List[float]:
    """Top-down placement keeping labels at least ``sep`` apart."""
    order = np.argsort(desired)[::-1]
    placed = [0.0] * len(desired)
    prev = math.inf
    for i in order:
        y = min(desired[i], prev - sep)
        placed[i] = y
        prev = y
    return placed


def _halo(width: float = 3.0):
    return [pe.withStroke(linewidth=width, foreground=SURFACE)]


def draw_lens_map(ax, data: ReportData) -> None:
    """Draw the front-view lens map into ``ax`` (mm, equal aspect)."""
    g = data.geometry
    x0, x1, y0, y1 = _lens_extent(data)
    ax.set_xlim(x0, x1)
    ax.set_ylim(y0, y1)
    ax.set_aspect("equal", adjustable="box")
    ax.set_axis_off()
    ax.set_facecolor(SURFACE)

    r = min(data.frame.corner_radius_mm, data.frame.lens_height_mm / 2.5)
    for geom in g.values():
        ax.add_patch(FancyBboxPatch((geom.x0, geom.y0), geom.width, geom.height,
                                    boxstyle=f"round,pad=0,rounding_size={r}",
                                    fill=False, ec=INK2, lw=1.6, zorder=2))
        ax.text(geom.cx, geom.y1 + 2.0, {"R": "R  right eye", "L": "L  left eye"}[geom.eye],
                ha="center", va="bottom", color=INK, fontsize=10.5, fontweight="bold", family=FONT)
    bridge_y = max(g["R"].y1, g["L"].y1) - 6.0
    ax.plot([g["R"].x1, g["L"].x0], [bridge_y, bridge_y], color=INK2, lw=1.6, solid_capstyle="round", zorder=2)

    drawn = [row for row in data.rows if row.color is not None]
    for row in drawn:
        for geom in g.values():
            p = _picture_points(row, geom)
            if len(p) >= 3:
                _draw_zone(ax, p, row.color)
            elif len(p):
                ax.scatter(p[:, 0], p[:, 1], s=40, color=row.color, edgecolors=SURFACE, linewidths=2, zorder=4)

    for geom in g.values():
        ax.plot(geom.pupil_x, 0.0, marker="+", ms=15, mew=1.8, color=INK, zorder=6)

    # Direct labels in a column beside each lens, with leader lines.
    for geom in g.values():
        items = [(row, _picture_points(row, geom)) for row in drawn]
        items = [(row, p) for row, p in items if len(p)]
        if not items:
            continue
        centres = [np.median(p, axis=0) for _, p in items]
        ys = _spread_labels([float(c[1]) for c in centres], LABEL_SEP_MM)
        right_side = geom.eye == "L"
        dot_x = geom.x1 + 2.0 if right_side else geom.x0 - 2.0
        text_x = dot_x + (1.6 if right_side else -1.6)
        for (row, _), c, y in zip(items, centres, ys):
            ax.plot([dot_x, c[0]], [y, c[1]], color=INK3, lw=0.8, zorder=2.5)
            ax.scatter([dot_x], [y], s=34, color=row.color, edgecolors=SURFACE, linewidths=1.5, zorder=5)
            ax.text(text_x, y, row.label[:16], ha="left" if right_side else "right", va="center",
                    color=INK, fontsize=9.5, family=FONT, zorder=6, path_effects=_halo())

    # 10 mm scale bar under the right lens.
    sx, sy = g["R"].x0, y0 + 4.0
    ax.plot([sx, sx + 10.0], [sy, sy], color=INK2, lw=1.6, solid_capstyle="butt")
    for x in (sx, sx + 10.0):
        ax.plot([x, x], [sy - 0.8, sy + 0.8], color=INK2, lw=1.2)
    ax.text(sx + 12.0, sy, "10 mm", va="center", ha="left", color=INK2, fontsize=8.5, family=FONT)
    if not drawn:
        ax.text(0.0, y0 + 4.0, "No captured task with lens points", ha="center", va="center",
                color=INK2, fontsize=10, family=FONT)


def _lens_map_height_in(data: ReportData, width_frac: float) -> float:
    x0, x1, y0, y1 = _lens_extent(data)
    return FIG_WIDTH_IN * width_frac * (y1 - y0) / (x1 - x0)


def _lens_legend_handles(data: ReportData) -> list:
    handles = [Patch(facecolor=r.color, edgecolor=r.color, alpha=0.6, label=r.label[:16])
               for r in data.rows if r.color is not None]
    handles.append(Line2D([], [], marker="+", ms=11, mew=1.8, color=INK, ls="none",
                          label="pupil, looking straight ahead"))
    return handles


def _footer(fig: Figure, height_in: float, bold: bool = False) -> None:
    fig.text(0.5, 0.18 / height_in, FOOTER, ha="center", va="bottom", color=INK if bold else INK2,
             fontsize=10 if bold else 9, fontweight="bold" if bold else "normal", family=FONT)


def _new_figure(height_in: float) -> Figure:
    return Figure(figsize=(FIG_WIDTH_IN, height_in), dpi=DPI, facecolor=SURFACE)


def _save(fig: Figure, path: str) -> str:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    fig.savefig(path, dpi=DPI, facecolor=SURFACE)
    return path


def save_lens_map(source, path: str, frame: Optional[FrameSpec] = None) -> str:
    """Lens map PNG, 1200 px wide. Returns ``path``."""
    data = source if isinstance(source, ReportData) else build_report_data(source, frame)
    map_h = _lens_map_height_in(data, 0.96)
    top, bottom = 0.6, 0.95
    H = map_h + top + bottom
    fig = _new_figure(H)
    ax = fig.add_axes([0.02, bottom / H, 0.96, map_h / H])
    draw_lens_map(ax, data)
    fig.text(0.03, 1 - 0.38 / H, "Lens map  ·  front view, as you face the wearer", fontsize=12,
             fontweight="bold", color=INK, family=FONT)
    handles = _lens_legend_handles(data)
    fig.legend(handles=handles, loc="lower center", bbox_to_anchor=(0.5, 0.42 / H), ncol=min(len(handles), 5),
               frameon=False, fontsize=9, labelcolor=INK2, handlelength=1.4, prop={"family": FONT})
    _footer(fig, H)
    return _save(fig, path)


# --------------------------------------------------------------------------
# Dioptre strip
# --------------------------------------------------------------------------

BAND_Y = (0.22, 0.50)
LABEL_ROWS = (0.62, 0.88, 0.02)
CM_TICKS = (100, 70, 50, 40, 33, 25, 20, 15, 12, 10)


def _strip_xmax(data: ReportData) -> float:
    values = [5.0] + [r.demand_D for r in data.rows if math.isfinite(r.demand_D)]
    if math.isfinite(data.near_D):
        values.append(data.near_D)
    return float(min(12.0, math.ceil(max(values) + 0.75)))


def _strip_handles(data: ReportData) -> list:
    handles = []
    if math.isfinite(data.near_D) and math.isfinite(data.far_D) and data.near_D > data.far_D:
        handles += [Patch(facecolor=BAND_CLEAR, edgecolor=INK2, lw=0.8, label="clear focusing range"),
                    Patch(facecolor=BAND_COMFORT, edgecolor=INK2, lw=0.8, label="comfortable half (used for add)")]
        if data.focus.far.is_bound:
            handles.append(Patch(facecolor=BAND_CLEAR, edgecolor=INK2, hatch="////", lw=0.8,
                                 label=f"assumed clear, not tested (> {FAR_LIMIT_MM / 10:.0f} cm)"))
    if any(r.gap_span for r in data.rows):
        handles.append(Patch(facecolor=STATUS["critical"], edgecolor=STATUS["critical"], label="gap: outside clear range"))
    handles.append(Line2D([], [], marker="o", ms=8, color=INK2, mec=SURFACE, mew=1.5, ls="none", label="task demand"))
    return handles


def _strip_legend(fig: Figure, data: ReportData, y_top: float) -> None:
    handles = _strip_handles(data)
    fig.legend(handles=handles, loc="upper left", bbox_to_anchor=(0.04, y_top), ncol=min(len(handles), 3),
               frameon=False, labelcolor=INK2, handlelength=1.4, columnspacing=1.6,
               prop={"family": FONT, "size": 8.5})


def draw_dioptre_strip(ax, data: ReportData) -> None:
    """Clear focusing range as a band, task demands as markers, gaps in red."""
    xmax = _strip_xmax(data)
    ax.set_xlim(0, xmax)
    ax.set_ylim(0, 1.12)
    ax.set_facecolor(SURFACE)
    for s in ("left", "right", "top"):
        ax.spines[s].set_visible(False)
    ax.spines["bottom"].set_color(INK2)
    ax.set_yticks([])
    ax.xaxis.set_major_locator(MultipleLocator(1.0 if xmax <= 8 else 2.0))
    ax.xaxis.set_minor_locator(MultipleLocator(0.25))
    ax.tick_params(axis="x", colors=INK2, labelsize=9, labelcolor=INK2)
    ax.set_xlabel("Focusing demand (dioptres, D = 100 / distance in cm)", color=INK2, fontsize=9, family=FONT)

    top = ax.secondary_xaxis("top")
    ticks = [100.0 / cm for cm in CM_TICKS if 100.0 / cm <= xmax]
    top.set_xticks(ticks)
    top.set_xticklabels([f"{cm}" for cm in CM_TICKS if 100.0 / cm <= xmax])
    top.tick_params(colors=INK3, labelsize=8.5, labelcolor=INK2, length=3)
    top.spines["top"].set_visible(False)
    top.set_xlabel("distance (cm)", color=INK2, fontsize=8.5, family=FONT, labelpad=2)

    y0, y1 = BAND_Y
    near, far = data.near_D, data.far_D
    if math.isfinite(near) and math.isfinite(far) and near > far:
        ax.add_patch(Rectangle((far, y0), near - far, y1 - y0, facecolor=BAND_CLEAR, edgecolor=INK2, lw=0.8, zorder=2))
        ax.add_patch(Rectangle((far, y0), (near - far) / 2.0, y1 - y0, facecolor=BAND_COMFORT, edgecolor=INK2, lw=0.8, zorder=2))
        if data.focus.far.is_bound:
            ax.add_patch(Rectangle((far, y0), min(1000.0 / FAR_LIMIT_MM, near) - far, y1 - y0, fill=False,
                                   hatch="////", edgecolor=INK2, lw=0, alpha=0.45, zorder=2.2))
        if data.focus.near.is_bound:
            ax.plot([near, near], [y0 - 0.06, y1 + 0.06], color=INK, lw=1.4, ls=(0, (2, 1.5)), zorder=3)
            ax.text(near, y1 + 0.08, f"near point beyond {NEAR_LIMIT_MM / 10:.0f} cm", ha="center", va="bottom",
                    fontsize=8, color=INK2, family=FONT, path_effects=_halo())
    elif math.isfinite(near):
        ax.plot([near, near], [y0, y1], color=INK, lw=1.4, zorder=3)
    if not (math.isfinite(near) and math.isfinite(far)):
        ax.text(xmax / 2, (y0 + y1) / 2, "focus tests not done: clear range unknown", ha="center", va="center",
                fontsize=9, color=INK2, family=FONT, zorder=2)

    for row in data.rows:
        if row.gap_span:
            lo, hi = row.gap_span
            ax.add_patch(Rectangle((lo, y0 + 0.07), hi - lo, y1 - y0 - 0.14, facecolor=STATUS["critical"],
                                   edgecolor="none", zorder=4))

    # Markers and labels, de-collided into up to three rows.
    rows = sorted([r for r in data.rows if math.isfinite(r.demand_D)], key=lambda r: r.demand_D)
    fig = ax.figure
    px_per_D = ax.get_position().width * fig.get_figwidth() * fig.dpi / xmax
    right_edge = [-math.inf] * len(LABEL_ROWS)
    yc = (y0 + y1) / 2.0
    for r in rows:
        ax.scatter([r.demand_D], [yc], s=80, color=r.color or INK2, edgecolors=SURFACE, linewidths=2, zorder=5)
        text = r.label[:16] + (f"  gap {r.gap_D:.2f} D" if r.gap_span else "")
        half = 0.5 * len(text) * 9 * 0.6 * fig.dpi / 72.0 / px_per_D
        slot = next((i for i, e in enumerate(right_edge) if r.demand_D - half > e + 0.08), 0)
        right_edge[slot] = r.demand_D + half
        ty = LABEL_ROWS[slot]
        ax.plot([r.demand_D, r.demand_D], [yc, ty + (0.0 if ty > yc else 0.16)], color=INK3, lw=0.7, zorder=1)
        ax.text(r.demand_D, ty, text, ha="center", va="bottom", fontsize=9, color=INK, family=FONT,
                zorder=6, path_effects=_halo())


def save_dioptre_strip(source, path: str, frame: Optional[FrameSpec] = None) -> str:
    """Dioptre strip PNG, 1200 px wide. Returns ``path``."""
    data = source if isinstance(source, ReportData) else build_report_data(source, frame)
    H = 3.6
    fig = _new_figure(H)
    fig.text(0.03, 1 - 0.36 / H, "Focusing range and task demands", fontsize=12, fontweight="bold",
             color=INK, family=FONT)
    ax = fig.add_axes([0.05, 1.6 / H, 0.90, 1.05 / H])
    draw_dioptre_strip(ax, data)
    _strip_legend(fig, data, 0.95 / H)
    _footer(fig, H)
    return _save(fig, path)


# --------------------------------------------------------------------------
# Card
# --------------------------------------------------------------------------

def _fmt(value: float, spec: str) -> str:
    return format(value, spec) if value is not None and math.isfinite(value) else "—"


def _add_text(row: TaskRow) -> str:
    if not math.isfinite(row.add_D):
        return "—"
    return ("≥ " if row.add_is_minimum else "") + f"+{row.add_D:.2f}"


TABLE_COLUMNS = (  # (header, x in axes fraction, alignment)
    ("Task", 0.04, "left"),
    ("Distance\n(cm)", 0.40, "right"),
    ("Demand\n(D)", 0.53, "right"),
    ("Eye angle\n(° down)", 0.68, "right"),
    ("Lens drop\n(mm)", 0.82, "right"),
    ("Tentative\nadd (D)", 0.98, "right"),
)


def _draw_table(ax, data: ReportData) -> None:
    n = len(data.rows)
    ax.set_xlim(0, 1)
    ax.set_ylim(n + 1.4, 0)
    ax.set_axis_off()
    for head, x, ha in TABLE_COLUMNS:
        ax.text(x, 0.95, head, ha=ha, va="bottom", fontsize=8.5, color=INK2, family=FONT, linespacing=1.1)
    ax.plot([0, 1], [1.12, 1.12], color=INK2, lw=0.7)
    for i, r in enumerate(data.rows):
        y = 1.75 + i
        ax.scatter([0.015], [y], s=60, marker="s", color=r.color or INK2, edgecolors=SURFACE, linewidths=1)
        values = (r.label[:22], _fmt(r.distance_cm, ".1f"), _fmt(r.demand_D, ".2f"),
                  _fmt(r.down_deg, "+.1f"), _fmt(r.drop_mm, "+.1f"), _add_text(r))
        for (head, x, ha), v in zip(TABLE_COLUMNS, values):
            ax.text(x, y, v, ha=ha, va="center", fontsize=10, color=INK, family=FONT)
    if not data.rows:
        ax.text(0.04, 1.75, "No captured tasks.", va="center", fontsize=10, color=INK2, family=FONT)


FLAG_WRAP = 96


FLAG_LINE = 0.62  # continuation-line step, in flag rows


def _flag_lines(flags: Sequence[Flag]) -> float:
    return max(1.0, sum(1.0 + FLAG_LINE * (len(textwrap.wrap(f.text, FLAG_WRAP)) - 1) + 0.3 for f in flags))


def _draw_flags(ax, flags: Sequence[Flag]) -> None:
    """One row per flag: status icon, severity word, wrapped text (never colour alone)."""
    ax.set_xlim(0, 1)
    ax.set_ylim(_flag_lines(flags) + 0.3, -0.3)
    ax.set_axis_off()
    if not flags:
        ax.text(0.04, 0.5, "No flags raised.", va="center", fontsize=10, color=INK2, family=FONT)
        return
    y = 0.0
    for f in flags:
        lines = textwrap.wrap(f.text, FLAG_WRAP)
        ax.scatter([0.018], [y + 0.5], s=190, color=STATUS[f.severity], edgecolors="none", zorder=2)
        ax.text(0.018, y + 0.5, "i" if f.severity == "info" else "!", ha="center", va="center", fontsize=9,
                fontweight="bold", color=INK, family=FONT, zorder=3)
        label = {"serious": "Check", "warning": "Note", "info": "Info"}[f.severity]
        ax.text(0.042, y + 0.5, label, ha="left", va="center", fontsize=9.5, fontweight="bold", color=INK, family=FONT)
        for k, line in enumerate(lines):
            ax.text(0.112, y + 0.5 + FLAG_LINE * k, line, ha="left", va="center", fontsize=9.5, color=INK, family=FONT)
        y += 1.0 + FLAG_LINE * (len(lines) - 1) + 0.3


def save_card(source, path: str, frame: Optional[FrameSpec] = None) -> str:
    """Summary card PNG (lens map, strip, table, flags, footer), 1200 px wide."""
    data = source if isinstance(source, ReportData) else build_report_data(source, frame)
    sections = [  # (name, height in inches)
        ("header", 0.85),
        ("map_title", 0.32), ("map", _lens_map_height_in(data, 0.94)),
        ("strip_title", 0.34), ("strip_top", 0.5), ("strip", 1.0), ("strip_axis", 0.62), ("strip_legend", 0.55),
        ("table_title", 0.36), ("table", 0.36 * (len(data.rows) + 1.4)), ("table_note", 0.5),
        ("flags_title", 0.36), ("flags", 0.3 * (_flag_lines(data.flags) + 0.6)),
        ("footer", 0.6),
    ]
    H = sum(h for _, h in sections)
    fig = _new_figure(H)
    boxes, top = {}, H
    for name, h in sections:
        boxes[name] = ((top - h) / H, h / H)
        top -= h

    def axes(name, left=0.03, width=0.94):
        b, h = boxes[name]
        return fig.add_axes([left, b, width, h])

    def title(name, text):
        b, h = boxes[name]
        fig.text(0.03, b + 0.25 * h, text, fontsize=11, fontweight="bold", color=INK, family=FONT)

    b, h = boxes["header"]
    fig.text(0.03, b + 0.42 * h, "Nayan Mitra  ·  vision-use profile", fontsize=15, fontweight="bold",
             color=INK, family=FONT)
    fig.text(0.97, b + 0.45 * h, f"Session {data.created.replace('T', ' ')}", ha="right", fontsize=9,
             color=INK2, family=FONT)
    fig.add_artist(Line2D([0.03, 0.97], [b + 0.12 * h] * 2, color=INK2, lw=0.8))

    title("map_title", "Where the eyes cross the lens  (front view, as you face the wearer)")
    draw_lens_map(axes("map"), data)
    title("strip_title", "Focusing range vs task demand")
    b, h = boxes["strip_legend"]
    _strip_legend(fig, data, b + h)
    sb, sh = boxes["strip"]
    draw_dioptre_strip(fig.add_axes([0.05, sb, 0.90, sh]), data)
    title("table_title", "Tasks  (medians over the capture)")
    _draw_table(axes("table"), data)
    b, h = boxes["table_note"]
    fig.text(0.03, b + 0.2 * h, f"Tentative add: {TENTATIVE_LABEL}.  ≥ = minimum (near point beyond arm's length).\n"
             f"Eye angle and lens drop: mean of both eyes, relative to looking straight ahead.",
             fontsize=8.5, color=INK2, family=FONT, linespacing=1.5)
    title("flags_title", "Flags")
    _draw_flags(axes("flags"), data.flags)
    _footer(fig, H, bold=True)
    return _save(fig, path)


# --------------------------------------------------------------------------
# SMS
# --------------------------------------------------------------------------
#
# Compact format, version 1. One line, fields separated by ';', strictly
# within the GSM 03.38 basic character set (so 160 characters = 1 SMS):
#
#   NM1;NP=<near>;FP=<far>;T=<tasks>[;M=<n>];F=<flags>;NOT RX
#
#   NM1      header: Nayan Mitra SMS format version 1
#   NP       near point: <cm> | >65 (beyond arm's length) | ? (not done)
#   FP       far point:  <cm> (blur, likely short sight) | >70 (clear to the
#            test limit) | ? (not done)
#   T        tasks separated by '/', or '-' for none. Each task:
#               <name>:<cm>,<down>,<drop>,<add>
#            name  lower-case letters/digits, at most 8 characters
#            cm    median working distance, whole cm (demand D = 100 / cm)
#            down  eye-in-head angle, whole degrees, + = down
#            drop  lens drop below the pupil, whole mm, + = below
#            add   tentative add in D (0.25 steps, e.g. 1.75), '>' prefix =
#                  minimum (near point beyond arm's length), '?' = none
#            Unknown numbers are '?'.
#   M        number of tasks left out to stay within 160 characters (only
#            present when > 0)
#   F        flags separated by ',', or '-' for none:
#               FS frame too shallow for the lowest zone
#               SS likely short sight
#               NB near point beyond arm's length
#   NOT RX   fixed trailer: not a prescription
#
# Example:  NM1;NP=48;FP=>70;T=reading:40,22,10,1.25/sewing:30,25,12,1.75;F=FS;NOT RX
#
# ``parse_sms`` turns such a line back into the dict ``sms_fields`` builds:
#   {"v": 1,
#    "near": {"status": "measured"|"beyond"|"not_done", "cm": int|None},
#    "far":  {"status": "blur"|"clear"|"not_done", "cm": int|None},
#    "tasks": [{"name": str, "cm": int|None, "down_deg": int|None,
#               "drop_mm": int|None, "add": float|None, "add_min": bool}],
#    "omitted_tasks": int,
#    "flags": [str]}
# ("add_min" is always False when "add" is None.)

SMS_FLAG_CODES: Tuple[str, ...] = ("FS", "SS", "NB")
GSM7_BASIC = set(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?¡ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    "ÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà"
)
_NAME_RE = re.compile(r"^[a-z0-9]{1,8}$")
_INT_RE = re.compile(r"^-?\d+$")


def sms_name(name: str, max_len: int = 8) -> str:
    """Task name reduced to lower-case letters/digits."""
    clean = re.sub(r"[^a-z0-9]", "", name.lower())[:max_len]
    return clean or "task"


def _round_int(x) -> Optional[int]:
    return int(round(x)) if x is not None and math.isfinite(x) else None


def sms_fields(source, frame: Optional[FrameSpec] = None) -> dict:
    """The SMS content as a dict (rounded exactly as it will be encoded)."""
    data = source if isinstance(source, ReportData) else build_report_data(source, frame)
    near = {"status": "not_done", "cm": None}
    far = {"status": "not_done", "cm": None}
    if data.focus is not None:
        n, f = data.focus.near, data.focus.far
        if n.status == "measured":
            near = {"status": "measured", "cm": _round_int(n.median_cm)}
        elif n.status == "beyond_arms_length":
            near = {"status": "beyond", "cm": None}
        if f.status == "blur_before_limit":
            far = {"status": "blur", "cm": _round_int(f.median_cm)}
        elif f.status == "clear_to_limit":
            far = {"status": "clear", "cm": None}
    tasks = []
    for r in data.rows:
        add = float(r.add_D) if math.isfinite(r.add_D) else None
        tasks.append({"name": sms_name(r.name), "cm": _round_int(r.distance_cm), "down_deg": _round_int(r.down_deg),
                      "drop_mm": _round_int(r.drop_mm), "add": add, "add_min": bool(r.add_is_minimum and add is not None)})
    codes = {fl.code for fl in data.flags}
    return {"v": 1, "near": near, "far": far, "tasks": tasks, "omitted_tasks": 0,
            "flags": [c for c in SMS_FLAG_CODES if c in codes]}


def _num_token(v: Optional[int]) -> str:
    return "?" if v is None else str(int(v))


def _add_token(add: Optional[float], add_min: bool) -> str:
    if add is None:
        return "?"
    text = f"{add:.2f}".rstrip("0").rstrip(".")
    return (">" if add_min else "") + text


def format_sms(fields: dict) -> str:
    """Encode an ``sms_fields`` dict (see the format description above)."""
    near, far = fields["near"], fields["far"]
    np_tok = {"measured": _num_token(near["cm"]), "beyond": f">{NEAR_LIMIT_MM / 10:.0f}", "not_done": "?"}[near["status"]]
    fp_tok = {"blur": _num_token(far["cm"]), "clear": f">{FAR_LIMIT_MM / 10:.0f}", "not_done": "?"}[far["status"]]
    tasks = []
    for t in fields["tasks"]:
        if not _NAME_RE.match(t["name"]):
            raise ValueError(f"invalid SMS task name {t['name']!r}")
        tasks.append(f"{t['name']}:{_num_token(t['cm'])},{_num_token(t['down_deg'])},"
                     f"{_num_token(t['drop_mm'])},{_add_token(t['add'], t['add_min'])}")
    parts = ["NM1", f"NP={np_tok}", f"FP={fp_tok}", "T=" + ("/".join(tasks) or "-")]
    if fields.get("omitted_tasks", 0):
        parts.append(f"M={int(fields['omitted_tasks'])}")
    parts.append("F=" + (",".join(fields["flags"]) or "-"))
    parts.append("NOT RX")
    return ";".join(parts)


def fit_sms(fields: dict, limit: int = SMS_MAX_CHARS) -> dict:
    """Shorten names (8 -> 5 -> 3 characters), then drop trailing tasks
    (counted in ``omitted_tasks``) until the encoded line fits ``limit``."""
    out = json.loads(json.dumps(fields))
    for n in (8, 5, 3):
        for t in out["tasks"]:
            t["name"] = t["name"][:n]
        if len(format_sms(out)) <= limit:
            return out
    while out["tasks"] and len(format_sms(out)) > limit:
        out["tasks"].pop()
        out["omitted_tasks"] = out.get("omitted_tasks", 0) + 1
    if len(format_sms(out)) > limit:
        raise ValueError("SMS does not fit even without tasks")
    return out


def build_sms(source, frame: Optional[FrameSpec] = None) -> str:
    """One-SMS summary (<= 160 GSM-7 characters) of a session."""
    return format_sms(fit_sms(sms_fields(source, frame)))


def _parse_num(tok: str) -> Optional[int]:
    if tok == "?":
        return None
    if not _INT_RE.match(tok):
        raise ValueError(f"bad number {tok!r}")
    return int(tok)


def parse_sms(text: str) -> dict:
    """Decode an SMS line back into the ``sms_fields`` dict.

    Raises:
        ValueError: not a Nayan Mitra v1 line or a malformed field.
    """
    parts = text.strip().split(";")
    if len(parts) < 3 or parts[0] != "NM1":
        raise ValueError("not a Nayan Mitra SMS (expected header NM1)")
    if parts[-1] != "NOT RX":
        raise ValueError("missing 'NOT RX' trailer")
    kv: Dict[str, str] = {}
    for p in parts[1:-1]:
        key, sep, value = p.partition("=")
        if not sep or key not in ("NP", "FP", "T", "M", "F") or key in kv:
            raise ValueError(f"bad field {p!r}")
        kv[key] = value
    missing = {"NP", "FP", "T", "F"} - set(kv)
    if missing:
        raise ValueError(f"missing fields {sorted(missing)}")

    def point(tok: str, bound_status: str, value_status: str) -> dict:
        if tok == "?":
            return {"status": "not_done", "cm": None}
        if tok.startswith(">"):
            _parse_num(tok[1:])
            return {"status": bound_status, "cm": None}
        return {"status": value_status, "cm": _parse_num(tok)}

    tasks = []
    if kv["T"] != "-":
        for item in kv["T"].split("/"):
            name, sep, rest = item.partition(":")
            vals = rest.split(",")
            if not sep or not _NAME_RE.match(name) or len(vals) != 4:
                raise ValueError(f"bad task {item!r}")
            add_tok = vals[3]
            add_min = add_tok.startswith(">")
            add_tok = add_tok[1:] if add_min else add_tok
            if add_tok == "?":
                add, add_min = None, False
            else:
                try:
                    add = float(add_tok)
                except ValueError:
                    raise ValueError(f"bad add {vals[3]!r}") from None
            tasks.append({"name": name, "cm": _parse_num(vals[0]), "down_deg": _parse_num(vals[1]),
                          "drop_mm": _parse_num(vals[2]), "add": add, "add_min": add_min})
    flags = [] if kv["F"] == "-" else kv["F"].split(",")
    if any(f not in SMS_FLAG_CODES for f in flags):
        raise ValueError(f"unknown flag in {kv['F']!r}")
    return {
        "v": 1,
        "near": point(kv["NP"], "beyond", "measured"),
        "far": point(kv["FP"], "clear", "blur"),
        "tasks": tasks,
        "omitted_tasks": _parse_num(kv["M"]) if "M" in kv else 0,
        "flags": flags,
    }


def is_gsm7(text: str) -> bool:
    """True if every character is in the GSM 03.38 basic set (1 SMS = 160 chars)."""
    return all(c in GSM7_BASIC for c in text)


# --------------------------------------------------------------------------
# Everything at once
# --------------------------------------------------------------------------

def write_report(source, out_dir: str, stem: str = "report", frame: Optional[FrameSpec] = None) -> Dict[str, str]:
    """Write <stem>_lens_map.png, <stem>_strip.png, <stem>_card.png and <stem>_sms.txt."""
    data = build_report_data(source, frame)
    os.makedirs(out_dir, exist_ok=True)
    paths = {
        "lens_map": save_lens_map(data, os.path.join(out_dir, f"{stem}_lens_map.png")),
        "strip": save_dioptre_strip(data, os.path.join(out_dir, f"{stem}_strip.png")),
        "card": save_card(data, os.path.join(out_dir, f"{stem}_card.png")),
        "sms": os.path.join(out_dir, f"{stem}_sms.txt"),
    }
    with open(paths["sms"], "w", encoding="utf-8") as fh:
        fh.write(build_sms(data) + "\n")
    return paths
