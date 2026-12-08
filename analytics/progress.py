"""Higher-level statistics built from calculations: daily/weekly/monthly
summaries, period comparisons, long-term progress and recovery status."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Optional

from analytics import calculations as calc
from utils.date_utils import format_number, format_pace, month_bounds, previous_month_start


def day_summary(records: list[dict], d: date, body_weight_kg: Optional[float]) -> dict:
    day = calc.on_day(records, d)
    ex = calc.exercise_records(day)
    rest = [r for r in day if calc.is_rest(r) and r.get("status", "active") == "active"]
    distances = calc.distance_by_exercise(ex)
    cal = calc.estimate_day_calories(ex, body_weight_kg)
    if ex:
        status = "Active"
    elif rest:
        status = "Rest day"
    else:
        status = "No activity logged"
    return {
        "date": d,
        "total_exercises": len(ex),
        "total_duration": calc.total_duration(ex),
        "walking_km": distances.get("Walking", 0.0),
        "running_km": distances.get("Running", 0.0),
        "distances": distances,
        "pushups": calc.total_reps(ex, "Push-ups"),
        "pullups": calc.total_reps(ex, "Pull-ups"),
        "squats": calc.total_reps(ex, "Squats"),
        "reps_by_exercise": calc.reps_by_exercise(ex),
        "muscle_groups": sorted({r["category"] for r in ex}),
        "calories": cal,
        "status": status,
        "records": ex,
    }


def calories_cell(cal: dict) -> str:
    if cal["kcal"] is None:
        return "Not estimated (needs body weight in profile and exercise durations)"
    suffix = "" if cal["covered"] == cal["total"] else f" — covers {cal['covered']} of {cal['total']} exercises"
    return f"~{cal['kcal']} kcal (estimate){suffix}"


def daily_summary_row(summary: dict) -> dict:
    return {
        "Date": summary["date"].isoformat(),
        "Total_Exercises": summary["total_exercises"],
        "Total_Exercise_Duration": summary["total_duration"],
        "Walking_Distance": summary["walking_km"],
        "Running_Distance": summary["running_km"],
        "Total_Pushups": summary["pushups"],
        "Total_Pullups": summary["pullups"],
        "Total_Squats": summary["squats"],
        "Calories_Estimated": calories_cell(summary["calories"]),
        "Muscle_Groups_Trained": ", ".join(summary["muscle_groups"]),
        "Activity_Status": summary["status"],
    }


def period_stats(records: list[dict], start: date, end: date) -> dict:
    recs = calc.between(calc.exercise_records(records), start, end)
    names = sorted({r["name"] for r in recs})
    per_exercise = {}
    for name in names:
        ex = calc.for_exercise(recs, name)
        stats = {
            "sessions": len({r["date"] for r in ex}),
            "total_reps": calc.total_reps(ex) or None,
            "max_set": calc.max_reps_in_set(ex, name),
            "max_weight_kg": calc.max_weight(ex, name),
            "distance_km": calc.distance_by_exercise(ex).get(name),
            "duration_min": calc.total_duration(ex) or None,
            "avg_pace": calc.average_pace(ex, name),
        }
        per_exercise[name] = {k: v for k, v in stats.items() if v is not None}
    return {
        "start": start, "end": end,
        "active_days": len(calc.active_days(recs)),
        "rest_days_logged": len([d for d in calc.rest_days(records) if start <= d <= end]),
        "total_exercises": len(recs),
        "total_reps": calc.total_reps(recs),
        "total_distance_km": calc.total_distance(recs),
        "total_duration_min": calc.total_duration(recs),
        "frequency": calc.exercise_frequency(recs),
        "muscle_groups": calc.muscle_group_frequency(recs),
        "per_exercise": per_exercise,
        "avg_workout_duration": calc.average_workout_duration(recs),
    }


COMPARABLE_METRICS = [
    ("total_reps", "total reps", False),
    ("max_set", "best set (reps)", False),
    ("max_weight_kg", "max weight (kg)", False),
    ("distance_km", "distance (km)", False),
    ("duration_min", "time (min)", False),
    ("avg_pace", "avg pace (min/km)", True),
    ("sessions", "sessions", False),
]


def compare_periods(current: dict, previous: dict) -> list[dict]:
    """Like-for-like changes only: same exercise, same metric."""
    changes = []
    for name, cur in current["per_exercise"].items():
        prev = previous["per_exercise"].get(name)
        if not prev:
            continue
        for key, label, lower_better in COMPARABLE_METRICS:
            if key in cur and key in prev and prev[key]:
                pct = calc.percent_change(prev[key], cur[key])
                if pct is None or pct == 0:
                    continue
                improved = (pct < 0) if lower_better else (pct > 0)
                changes.append({"exercise": name, "metric": label, "previous": prev[key], "current": cur[key],
                                "change_pct": pct, "improved": improved})
    return changes


def format_change(c: dict) -> str:
    fmt = (lambda v: format_pace(v)) if "pace" in c["metric"] else (lambda v: format_number(v))
    arrow = "▲" if c["change_pct"] > 0 else "▼"
    return f"{c['exercise']} {c['metric']}: {fmt(c['previous'])} → {fmt(c['current'])} ({arrow}{abs(c['change_pct'])}%)"


def weekly_report(records: list[dict], week_start: date, target_days: Optional[int], today: date) -> dict:
    week_end = week_start + timedelta(days=6)
    current = period_stats(records, week_start, week_end)
    previous = period_stats(records, week_start - timedelta(days=7), week_start - timedelta(days=1))
    return {
        "week_start": week_start, "week_end": week_end,
        "current": current, "previous": previous,
        "changes": compare_periods(current, previous),
        "consistency": calc.weekly_consistency(records, week_start, target_days, up_to=today),
        "weekly_reps": calc.weekly_rep_totals(calc.between(records, week_start, week_end)),
    }


def monthly_report(records: list[dict], month_start: date, today: date) -> dict:
    start, end = month_bounds(month_start)
    prev_start = previous_month_start(start)
    prev_start, prev_end = month_bounds(prev_start)
    current = period_stats(records, start, end)
    previous = period_stats(records, prev_start, prev_end)
    weeks = []
    w = start - timedelta(days=start.weekday())
    while w <= min(end, today):
        weeks.append(calc.weekly_consistency(records, w, None, up_to=today) | {"week_start": w})
        w += timedelta(days=7)
    return {"month": start.strftime("%Y-%m"), "start": start, "end": end, "current": current,
            "previous": previous, "changes": compare_periods(current, previous), "weeks": weeks}


def long_term_progress(records: list[dict], today: date) -> dict:
    recs = calc.exercise_records(records)
    if not recs:
        return {"has_data": False}
    first = min(r["date"] for r in recs)
    span_days = (today - first).days + 1
    early = period_stats(recs, first, first + timedelta(days=27))
    recent = period_stats(recs, today - timedelta(days=27), today)
    monthly_active = defaultdict(int)
    for d in calc.active_days(recs):
        monthly_active[d.strftime("%Y-%m")] += 1
    return {
        "has_data": True, "first_log": first, "span_days": span_days,
        "total_active_days": len(calc.active_days(recs)),
        "total_exercises": len(recs),
        "early_period": early, "recent_period": recent,
        "changes": compare_periods(recent, early) if span_days >= 35 else [],
        "monthly_active_days": dict(sorted(monthly_active.items())),
        "frequency": calc.exercise_frequency(recs),
    }


def recovery_status(records: list[dict], wellness: list[dict], today: date) -> dict:
    """Python-side recovery assessment used by the planner and the safety layer."""
    recs = calc.exercise_records(records)
    last7 = calc.between(recs, today - timedelta(days=6), today)
    prev7 = calc.between(recs, today - timedelta(days=13), today - timedelta(days=7))
    last_trained: dict[str, int] = {}
    for r in recs:
        if r["date"] <= today:
            ago = (today - r["date"]).days
            last_trained[r["category"]] = min(ago, last_trained.get(r["category"], 10 ** 6))
    sets7 = sum(calc.sets_by_muscle_group(last7).values())
    sets_prev7 = sum(calc.sets_by_muscle_group(prev7).values())
    consecutive = calc.consecutive_training_days(recs, today)
    if consecutive == 0:
        consecutive_before = calc.consecutive_training_days(recs, today - timedelta(days=1))
    else:
        consecutive_before = consecutive
    recent_w = [w for w in wellness if (today - w["date"]).days <= 2]
    fatigue_values = [w["fatigue"] for w in recent_w if w.get("fatigue")]
    sore = sorted({g for w in recent_w for g in w.get("sore_groups", [])})
    pain = any(w.get("pain") for w in recent_w)
    active = calc.active_days(recs)
    days_since_last = (today - max(d for d in active if d <= today)).days if any(d <= today for d in active) else None

    reasons = []
    if pain:
        reasons.append("pain or injury reported in the last 3 days")
    if fatigue_values and max(fatigue_values) >= 4:
        reasons.append(f"high fatigue reported (level {max(fatigue_values)}/5)")
    if consecutive_before >= 6:
        reasons.append(f"{consecutive_before} consecutive training days")
    if sets_prev7 and sets7 > 1.5 * sets_prev7 and sets7 >= 20:
        reasons.append("training volume this week is much higher than last week")
    return {
        "days_since_last_workout": days_since_last,
        "consecutive_training_days": consecutive_before,
        "days_since_muscle_group": dict(sorted(last_trained.items(), key=lambda kv: kv[1])),
        "sets_last_7_days": sets7, "sets_previous_7_days": sets_prev7,
        "active_days_last_7": len(calc.active_days(last7)),
        "recent_fatigue": max(fatigue_values) if fatigue_values else None,
        "sore_muscle_groups": sore, "pain_reported": pain,
        "rest_recommended": bool(reasons), "rest_reasons": reasons,
    }


def history_digest(records: list[dict], start: date, end: date) -> list[dict]:
    """Compact per-day digest for AI context (only facts that were logged)."""
    out = []
    for d in sorted({r["date"] for r in records if start <= r["date"] <= end}):
        day = [r for r in records if r["date"] == d and r.get("status", "active") == "active"]
        items = []
        for r in day:
            if calc.is_rest(r):
                items.append("Rest day")
                continue
            parts = [r["name"]]
            if r.get("reps_per_set"):
                parts.append(f"{len(r['reps_per_set'])}x{'/'.join(map(str, r['reps_per_set']))}")
            elif r.get("total_reps"):
                parts.append(f"{r['total_reps']} reps")
            if r.get("weight_kg"):
                parts.append(f"@{format_number(r['weight_kg'])}kg")
            if r.get("distance_km"):
                parts.append(f"{format_number(r['distance_km'])}km")
            if r.get("duration_minutes"):
                parts.append(f"{format_number(r['duration_minutes'])}min")
            items.append(" ".join(parts))
        out.append({"date": d.isoformat(), "logged": items})
    return out
