"""Deterministic fitness calculations over parsed exercise records.

Records are dicts as produced by database.exercise_repository.parse_log_row.
Every function here is pure; Gemini is never asked to compute numbers.
Different exercises and different measurement types are never mixed into
one comparable number, except where a column explicitly asks for a sum
(e.g. "Total_Distance" across all cardio), which is labelled as such.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, timedelta
from typing import Iterable, Optional

from utils import exercise_catalog as catalog

RUNNING_PACE_MIN_DISTANCE_KM = 1.0


# ---- filtering -----------------------------------------------------------------
def is_rest(record: dict) -> bool:
    return record.get("category") == catalog.REST_CATEGORY


def exercise_records(records: Iterable[dict]) -> list[dict]:
    """Active, non-rest records."""
    return [r for r in records if r.get("status", "active") == "active" and not is_rest(r)]


def between(records: Iterable[dict], start: date, end: date) -> list[dict]:
    return [r for r in records if start <= r["date"] <= end]


def on_day(records: Iterable[dict], d: date) -> list[dict]:
    return [r for r in records if r["date"] == d]


def for_exercise(records: Iterable[dict], name: str) -> list[dict]:
    canonical = catalog.canonical_name(name).lower()
    return [r for r in records if r["name"].lower() == canonical]


# ---- basic quantities -------------------------------------------------------------
def kind_for_record(record: dict) -> str:
    return catalog.kind_for(record.get("name", ""), record.get("category"))


def effective_duration(record: dict) -> Optional[float]:
    """Total minutes of work. For timed holds the stored duration is per hold."""
    d = record.get("duration_minutes")
    if d is None:
        return None
    if kind_for_record(record) == "timed" and record.get("sets"):
        return round(d * record["sets"], 2)
    return d


def reps_of(record: dict) -> int:
    return int(record.get("total_reps") or 0)


def total_reps(records: Iterable[dict], exercise: Optional[str] = None) -> int:
    recs = for_exercise(records, exercise) if exercise else list(records)
    return sum(reps_of(r) for r in exercise_records(recs))


def reps_by_exercise(records: Iterable[dict]) -> dict[str, int]:
    out: Counter = Counter()
    for r in exercise_records(records):
        if r.get("total_reps"):
            out[r["name"]] += r["total_reps"]
    return dict(out)


def daily_rep_totals(records: Iterable[dict]) -> dict[date, dict[str, int]]:
    out: dict[date, Counter] = defaultdict(Counter)
    for r in exercise_records(records):
        if r.get("total_reps"):
            out[r["date"]][r["name"]] += r["total_reps"]
    return {d: dict(c) for d, c in sorted(out.items())}


def weekly_rep_totals(records: Iterable[dict]) -> dict[date, dict[str, int]]:
    out: dict[date, Counter] = defaultdict(Counter)
    for r in exercise_records(records):
        if r.get("total_reps"):
            week_start = r["date"] - timedelta(days=r["date"].weekday())
            out[week_start][r["name"]] += r["total_reps"]
    return {d: dict(c) for d, c in sorted(out.items())}


def exercise_frequency(records: Iterable[dict]) -> dict[str, int]:
    """Number of distinct days each exercise was performed."""
    days: dict[str, set] = defaultdict(set)
    for r in exercise_records(records):
        days[r["name"]].add(r["date"])
    return dict(sorted(((k, len(v)) for k, v in days.items()), key=lambda kv: (-kv[1], kv[0])))


def muscle_group_frequency(records: Iterable[dict]) -> dict[str, int]:
    days: dict[str, set] = defaultdict(set)
    for r in exercise_records(records):
        days[r["category"]].add(r["date"])
    return dict(sorted(((k, len(v)) for k, v in days.items()), key=lambda kv: (-kv[1], kv[0])))


def sets_by_muscle_group(records: Iterable[dict]) -> dict[str, int]:
    out: Counter = Counter()
    for r in exercise_records(records):
        out[r["category"]] += r.get("sets") or 1
    return dict(out)


def distance_by_exercise(records: Iterable[dict]) -> dict[str, float]:
    out: dict[str, float] = defaultdict(float)
    for r in exercise_records(records):
        if r.get("distance_km"):
            out[r["name"]] += r["distance_km"]
    return {k: round(v, 3) for k, v in out.items()}


def total_distance(records: Iterable[dict]) -> float:
    return round(sum(distance_by_exercise(records).values()), 3)


def total_duration(records: Iterable[dict]) -> float:
    return round(sum(effective_duration(r) or 0 for r in exercise_records(records)), 2)


def active_days(records: Iterable[dict]) -> list[date]:
    return sorted({r["date"] for r in exercise_records(records)})


def rest_days(records: Iterable[dict]) -> list[date]:
    return sorted({r["date"] for r in records if is_rest(r) and r.get("status", "active") == "active"})


# ---- pace & progression -------------------------------------------------------------
def pace_min_per_km(distance_km: Optional[float], duration_min: Optional[float]) -> Optional[float]:
    if not distance_km or not duration_min or distance_km <= 0 or duration_min <= 0:
        return None
    return round(duration_min / distance_km, 3)


def speed_kmh(distance_km: Optional[float], duration_min: Optional[float]) -> Optional[float]:
    if not distance_km or not duration_min:
        return None
    return round(distance_km / (duration_min / 60), 2)


def distance_progression(records: Iterable[dict], exercise: str) -> list[tuple[date, float]]:
    per_day: dict[date, float] = defaultdict(float)
    for r in exercise_records(for_exercise(records, exercise)):
        if r.get("distance_km"):
            per_day[r["date"]] += r["distance_km"]
    return [(d, round(v, 3)) for d, v in sorted(per_day.items())]


def pace_progression(records: Iterable[dict], exercise: str = "Running",
                     min_distance: float = 0.0) -> list[tuple[date, float]]:
    out = []
    for r in exercise_records(for_exercise(records, exercise)):
        if (r.get("distance_km") or 0) >= min_distance:
            p = pace_min_per_km(r.get("distance_km"), r.get("duration_minutes"))
            if p is not None:
                out.append((r["date"], p))
    return sorted(out)


def average_pace(records: Iterable[dict], exercise: str) -> Optional[float]:
    """Distance-weighted average pace over sessions that have both distance and time."""
    dist = dur = 0.0
    for r in exercise_records(for_exercise(records, exercise)):
        if r.get("distance_km") and r.get("duration_minutes"):
            dist += r["distance_km"]
            dur += r["duration_minutes"]
    return pace_min_per_km(dist, dur)


def max_reps_in_set(records: Iterable[dict], exercise: str) -> Optional[int]:
    values = [max(r["reps_per_set"]) for r in exercise_records(for_exercise(records, exercise)) if r.get("reps_per_set")]
    return max(values) if values else None


def max_weight(records: Iterable[dict], exercise: str) -> Optional[float]:
    values = [r["weight_kg"] for r in exercise_records(for_exercise(records, exercise)) if r.get("weight_kg")]
    return max(values) if values else None


def exercise_progression(records: Iterable[dict], exercise: str) -> list[dict]:
    """Per-day metrics for one exercise. Each metric stays separate."""
    by_day: dict[date, list[dict]] = defaultdict(list)
    for r in exercise_records(for_exercise(records, exercise)):
        by_day[r["date"]].append(r)
    out = []
    for d in sorted(by_day):
        recs = by_day[d]
        sets_known = [max(r["reps_per_set"]) for r in recs if r.get("reps_per_set")]
        weights = [r["weight_kg"] for r in recs if r.get("weight_kg")]
        dist = sum(r["distance_km"] or 0 for r in recs)
        dur = sum(effective_duration(r) or 0 for r in recs)
        holds = [r["duration_minutes"] for r in recs if r.get("duration_minutes")]
        out.append({
            "date": d,
            "total_reps": sum(reps_of(r) for r in recs) or None,
            "max_set": max(sets_known) if sets_known else None,
            "max_weight": max(weights) if weights else None,
            "distance_km": round(dist, 3) or None,
            "duration_minutes": round(dur, 2) or None,
            "longest_hold_minutes": max(holds) if holds else None,
            "pace": pace_min_per_km(dist, sum(r["duration_minutes"] or 0 for r in recs if r.get("distance_km"))),
        })
    return out


def average_workout_duration(records: Iterable[dict]) -> dict:
    """Average logged duration per active day — only over days with any duration logged."""
    per_day: dict[date, float] = defaultdict(float)
    days = set()
    for r in exercise_records(records):
        days.add(r["date"])
        if effective_duration(r):
            per_day[r["date"]] += effective_duration(r)
    avg = round(sum(per_day.values()) / len(per_day), 1) if per_day else None
    return {"average_minutes": avg, "days_with_duration": len(per_day), "active_days": len(days)}


def weekly_consistency(records: Iterable[dict], week_start: date, target_days: Optional[int] = None,
                       up_to: Optional[date] = None) -> dict:
    week_end = week_start + timedelta(days=6)
    last = min(week_end, up_to) if up_to else week_end
    days = [d for d in active_days(records) if week_start <= d <= last]
    elapsed = (last - week_start).days + 1
    return {
        "active_days": len(days),
        "days_elapsed": elapsed,
        "percent_of_week": round(100 * len(days) / 7, 1),
        "target_days": target_days,
        "percent_of_target": round(min(100.0, 100 * len(days) / target_days), 1) if target_days else None,
    }


def percent_change(old: Optional[float], new: Optional[float]) -> Optional[float]:
    if old in (None, 0) or new is None:
        return None
    return round(100 * (new - old) / old, 1)


def consecutive_training_days(records: Iterable[dict], up_to: date) -> int:
    days = set(active_days(records))
    count, d = 0, up_to
    while d in days:
        count += 1
        d -= timedelta(days=1)
    return count


# ---- calories (estimates only) ------------------------------------------------------
def met_for(record: dict) -> Optional[float]:
    info = catalog.lookup(record["name"])
    if record["name"] == "Running":
        speed = speed_kmh(record.get("distance_km"), record.get("duration_minutes"))
        if speed is None:
            return None
        # Approximation of the Compendium of Physical Activities running values.
        return max(6.0, min(16.0, round(speed * 1.0, 1)))
    if record["name"] == "Walking":
        speed = speed_kmh(record.get("distance_km"), record.get("duration_minutes"))
        if speed is None:
            return 3.5
        return 2.8 if speed < 4 else 3.5 if speed < 5.5 else 4.3 if speed < 6.5 else 5.0
    return info.met if info else None


def estimate_calories(record: dict, body_weight_kg: Optional[float]) -> Optional[float]:
    """kcal ≈ MET × body weight (kg) × hours. Only when duration and body weight are known."""
    duration = effective_duration(record)
    met = met_for(record)
    if not body_weight_kg or not duration or met is None:
        return None
    return round(met * body_weight_kg * duration / 60, 0)


def estimate_day_calories(records: Iterable[dict], body_weight_kg: Optional[float]) -> dict:
    recs = exercise_records(records)
    estimates = [estimate_calories(r, body_weight_kg) for r in recs]
    known = [e for e in estimates if e is not None]
    return {"kcal": round(sum(known)) if known else None, "covered": len(known), "total": len(recs)}


# ---- personal records -----------------------------------------------------------------
PR_LABELS = {
    "max_reps_single_set": ("Max reps in one set", "reps"),
    "max_weight": ("Heaviest weight", "kg"),
    "longest_distance": ("Longest distance", "km"),
    "best_pace": ("Best pace", "min/km"),
    "longest_hold": ("Longest hold", "s"),
}


def compute_personal_records(records: Iterable[dict]) -> dict[tuple[str, str], dict]:
    """Best values per (record type, exercise), with the date/log that achieved them first."""
    best: dict[tuple[str, str], dict] = {}

    def consider(rtype: str, exercise: str, value: float, r: dict, lower_is_better: bool = False):
        key = (rtype, exercise)
        current = best.get(key)
        better = current is None or (value < current["value"] if lower_is_better else value > current["value"])
        if better:
            best[key] = {"type": rtype, "exercise": exercise, "value": value, "unit": PR_LABELS[rtype][1],
                         "date": r["date"], "log_id": r.get("log_id", "")}

    ordered = sorted(exercise_records(records), key=lambda r: (r["date"], r.get("timestamp", ""), r.get("log_id", "")))
    for r in ordered:
        name = r["name"]
        kind = catalog.kind_for(name, r.get("category"))
        if r.get("reps_per_set"):
            consider("max_reps_single_set", name, max(r["reps_per_set"]), r)
        if r.get("weight_kg"):
            consider("max_weight", name, r["weight_kg"], r)
        if r.get("distance_km") and (name in catalog.CARDIO_DISTANCE_EXERCISES or kind == "cardio"):
            consider("longest_distance", name, r["distance_km"], r)
        if name == "Running" and (r.get("distance_km") or 0) >= RUNNING_PACE_MIN_DISTANCE_KM:
            p = pace_min_per_km(r["distance_km"], r.get("duration_minutes"))
            if p:
                consider("best_pace", name, p, r, lower_is_better=True)
        if kind == "timed" and r.get("duration_minutes"):
            consider("longest_hold", name, round(r["duration_minutes"] * 60), r)
    return best


def new_personal_records(stored: dict[tuple[str, str], dict], computed: dict[tuple[str, str], dict]) -> list[dict]:
    """PRs in `computed` that beat (or don't exist in) the stored PR table."""
    out = []
    for key, rec in computed.items():
        old = stored.get(key)
        if old is None or old.get("value") is None:
            out.append(dict(rec, previous=None))
            continue
        lower_better = rec["type"] == "best_pace"
        if (rec["value"] < old["value"]) if lower_better else (rec["value"] > old["value"]):
            out.append(dict(rec, previous=old["value"]))
    return out
