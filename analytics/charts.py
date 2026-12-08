"""Matplotlib progress charts rendered to PNG bytes for Telegram.

Each panel shows exactly one exercise and one measurement type — metrics are
never mixed on a shared axis.
"""
from __future__ import annotations

import io
from datetime import date, timedelta
from typing import Optional

import matplotlib

matplotlib.use("Agg")
import matplotlib.dates as mdates  # noqa: E402
import matplotlib.pyplot as plt  # noqa: E402

from analytics import calculations as calc  # noqa: E402
from utils import exercise_catalog as catalog  # noqa: E402

ACCENT = "#2563EB"
SECOND = "#0F766E"
GRID = "#E5E7EB"


class ChartUnavailable(Exception):
    """Raised with a user-friendly reason when a chart cannot be drawn."""


CHART_ALIASES = {
    "weight": "bodyweight", "bodyweight": "bodyweight", "body weight": "bodyweight",
    "consistency": "consistency", "weekly": "consistency", "frequency": "consistency",
}


def _style(ax, title: str, ylabel: str):
    ax.set_title(title, fontsize=12, loc="left", color="#111827")
    ax.set_ylabel(ylabel, color="#374151")
    ax.grid(axis="y", color=GRID, linewidth=0.8)
    ax.spines[["top", "right"]].set_visible(False)
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%d %b"))
    for label in ax.get_xticklabels():
        label.set_rotation(30)
        label.set_ha("right")


def _plot(ax, points: list[tuple[date, float]], color: str, invert: bool = False):
    xs, ys = zip(*points)
    ax.plot(xs, ys, marker="o", color=color, linewidth=2, markersize=5)
    if invert:
        ax.invert_yaxis()
    if len(points) == 1:
        ax.set_xlim(xs[0] - timedelta(days=3), xs[0] + timedelta(days=3))


def _png(fig) -> bytes:
    buf = io.BytesIO()
    fig.tight_layout()
    fig.savefig(buf, format="png", dpi=150, facecolor="white")
    plt.close(fig)
    return buf.getvalue()


def _exercise_panels(records: list[dict], name: str) -> list[tuple[str, str, list, bool]]:
    prog = calc.exercise_progression(records, name)
    kind = catalog.kind_for(name)
    panels = []

    def series(key):
        return [(p["date"], p[key]) for p in prog if p.get(key) is not None]

    if kind == "cardio" or any(p.get("distance_km") for p in prog):
        if series("distance_km"):
            panels.append((f"{name}: distance per day", "km", series("distance_km"), False))
        pace = calc.pace_progression(records, name)
        if pace:
            panels.append((f"{name}: pace per session (lower is faster)", "min/km", pace, True))
        elif series("duration_minutes"):
            panels.append((f"{name}: time per day", "minutes", series("duration_minutes"), False))
    elif kind == "timed":
        holds = [(d, v * 60) for d, v in series("longest_hold_minutes")]
        if holds:
            panels.append((f"{name}: longest hold", "seconds", holds, False))
    else:
        if series("max_weight"):
            panels.append((f"{name}: heaviest weight", "kg", series("max_weight"), False))
        if series("max_set"):
            panels.append((f"{name}: best set", "reps", series("max_set"), False))
        if series("total_reps"):
            panels.append((f"{name}: total reps per day", "reps", series("total_reps"), False))
    return panels


def exercise_chart(records: list[dict], name: str) -> tuple[bytes, str]:
    canonical = catalog.canonical_name(name)
    panels = _exercise_panels(records, canonical)
    if not panels:
        raise ChartUnavailable(f"I don't have any logged {canonical} data to chart yet.")
    fig, axes = plt.subplots(len(panels), 1, figsize=(8, 3.2 * len(panels)), squeeze=False)
    for ax, (title, ylabel, points, invert) in zip(axes[:, 0], panels):
        _plot(ax, points, ACCENT if not invert else SECOND, invert)
        _style(ax, title, ylabel)
    sessions = len({r["date"] for r in calc.exercise_records(calc.for_exercise(records, canonical))})
    caption = f"📈 {canonical} progress — {sessions} logged day(s)."
    if sessions < 3:
        caption += " Trends become meaningful after a few more sessions."
    return _png(fig), caption


def bodyweight_chart(history: list[tuple[date, str]]) -> tuple[bytes, str]:
    points = []
    for d, value in history:
        try:
            points.append((d, float(value)))
        except (TypeError, ValueError):
            continue
    if not points:
        raise ChartUnavailable("No body weight saved yet. Use /editprofile weight 68 to record it.")
    fig, ax = plt.subplots(figsize=(8, 3.6))
    _plot(ax, points, ACCENT)
    _style(ax, "Body weight", "kg")
    return _png(fig), f"⚖️ Body weight — {len(points)} entr{'y' if len(points) == 1 else 'ies'} from your profile updates."


def consistency_chart(records: list[dict], today: date, weeks: int = 12) -> tuple[bytes, str]:
    start = today - timedelta(days=today.weekday()) - timedelta(weeks=weeks - 1)
    labels, values = [], []
    for i in range(weeks):
        ws = start + timedelta(weeks=i)
        labels.append(ws)
        values.append(calc.weekly_consistency(records, ws, None, up_to=today)["active_days"])
    if not any(values):
        raise ChartUnavailable("No workouts logged in the last 12 weeks yet.")
    fig, ax = plt.subplots(figsize=(8, 3.6))
    ax.bar(labels, values, width=5, color=ACCENT)
    ax.set_ylim(0, 7)
    _style(ax, "Active days per week", "days")
    return _png(fig), "📅 Active days per week (last 12 weeks)."


def build_chart(target: str, records: list[dict], today: date,
                bodyweight_history: Optional[list[tuple[date, str]]] = None) -> tuple[bytes, str]:
    key = CHART_ALIASES.get(target.strip().lower())
    if key == "bodyweight":
        return bodyweight_chart(bodyweight_history or [])
    if key == "consistency":
        return consistency_chart(records, today)
    if not target.strip():
        raise ChartUnavailable("Tell me what to chart, e.g. /chart pushups, /chart running, /chart weight.")
    return exercise_chart(records, target)
