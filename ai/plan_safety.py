"""Deterministic safety layer applied to every AI-generated workout.

The model is asked to be safe, but these rules are enforced in Python regardless
of what it returns: volume caps, recovery days, soreness/pain handling, load
progression limits, warm-up/cool-down presence and session-length limits.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Optional

from utils import exercise_catalog as catalog

LIMITS = {
    # experience: (max sets per exercise, max exercises, max total sets)
    "beginner": (3, 6, 15),
    "intermediate": (4, 7, 20),
    "advanced": (5, 8, 24),
}
MAX_WEIGHT_INCREASE_KG = 2.5
DEFAULT_WARMUP = ["5 min easy walk or marching in place", "Arm circles and leg swings (1 min)",
                  "1 light set of the first exercise"]
DEFAULT_COOLDOWN = ["3-5 min easy walk", "Gentle stretches for the muscles trained (20-30 s each)"]
RECOVERY_DAY = {
    "type": "recovery", "focus": "Active recovery",
    "warmup": ["Easy breathing and joint circles (2 min)"],
    "exercises": [
        {"name": "Walking", "muscle_group": "Cardio", "sets": 1, "reps": "20-30 min easy pace",
         "weight_kg": None, "weight_note": None, "rest_seconds": 0,
         "explanation": "Light movement aids recovery without adding training stress."},
        {"name": "Stretching", "muscle_group": "Flexibility", "sets": 1, "reps": "10 min",
         "weight_kg": None, "weight_note": None, "rest_seconds": 0,
         "explanation": "Gentle mobility for stiff areas. Stop if anything hurts."},
    ],
    "cooldown": ["Relaxed breathing (2 min)"],
}


def experience_level(profile: dict) -> str:
    level = (profile.get("experience") or "").lower()
    return level if level in LIMITS else "beginner"  # unknown -> safest assumptions


def _to_int(value, default: int, lo: int, hi: int) -> int:
    try:
        v = int(float(value))
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, v))


def normalize_exercise_item(item: dict) -> Optional[dict]:
    if not isinstance(item, dict) or not str(item.get("name") or "").strip():
        return None
    name = catalog.canonical_name(str(item["name"]))
    info = catalog.lookup(name)
    group = catalog.normalize_category(str(item.get("muscle_group") or "")) or (info.category if info else "Other")
    weight = item.get("weight_kg")
    try:
        weight = round(float(weight), 1) if weight not in (None, "") else None
        if weight is not None and weight <= 0:
            weight = None
    except (TypeError, ValueError):
        weight = None
    return {
        "name": name, "muscle_group": group,
        "sets": _to_int(item.get("sets"), 3, 1, 10),
        "reps": str(item.get("reps") or "10-12")[:40],
        "weight_kg": weight,
        "weight_note": (str(item["weight_note"])[:160] if item.get("weight_note") else None),
        "rest_seconds": _to_int(item.get("rest_seconds"), 60, 0, 300),
        "explanation": str(item.get("explanation") or "")[:300],
    }


def estimate_duration_minutes(day: dict) -> int:
    """Python estimate: warm-up + work sets (~45 s each, or stated minutes) + rest + cool-down."""
    if not day.get("exercises"):
        return 10 if day.get("type") == "recovery" else 0
    total_seconds = 6 * 60 + 5 * 60  # warm-up + cool-down
    for ex in day["exercises"]:
        reps = ex.get("reps", "")
        minutes = _minutes_in(reps)
        if minutes:
            total_seconds += minutes * 60 * ex["sets"]
        else:
            total_seconds += ex["sets"] * 45
        total_seconds += max(ex["sets"] - 1, 0) * ex["rest_seconds"] + 60  # transition
    return int(round(total_seconds / 60 / 5) * 5) or 5


def _minutes_in(text: str) -> Optional[float]:
    import re

    m = re.search(r"(\d+(?:\.\d+)?)(?:\s*-\s*(\d+(?:\.\d+)?))?\s*(min|minutes)", text.lower())
    if m:
        return float(m.group(2) or m.group(1))
    s = re.search(r"(\d+)(?:\s*-\s*(\d+))?\s*(s|sec|seconds)\b", text.lower())
    if s:
        return float(s.group(2) or s.group(1)) / 60
    return None


def apply_day_safety(day: dict, profile: dict, recovery: dict, best_weights: dict[str, float],
                     blocked_groups: Optional[set[str]] = None) -> tuple[dict, list[str]]:
    """Return (safe_day, adjustments). `day` uses the planner day structure."""
    notes: list[str] = []
    level = experience_level(profile)
    max_sets, max_exercises, max_total = LIMITS[level]
    blocked = set(blocked_groups or set()) | set(recovery.get("sore_muscle_groups") or [])

    day_type = day.get("type") if day.get("type") in {"workout", "recovery", "rest"} else "workout"
    exercises = [e for e in (normalize_exercise_item(x) for x in day.get("exercises") or []) if e]

    if recovery.get("pain_reported") and day_type == "workout":
        notes.append("Pain/injury was reported recently, so this is a gentle recovery session only. "
                      "Please get persistent pain checked by a qualified professional.")
        return _recovery_day(day), notes

    kept = []
    for ex in exercises:
        if ex["muscle_group"] in blocked and ex["muscle_group"] not in {"Cardio", "Flexibility"}:
            notes.append(f"Removed {ex['name']} — {ex['muscle_group'].lower()} reported sore or trained hard recently.")
            continue
        if ex["sets"] > max_sets:
            notes.append(f"{ex['name']}: sets capped at {max_sets} for {level} level.")
            ex["sets"] = max_sets
        best = best_weights.get(ex["name"])
        if ex["weight_kg"] is not None:
            if best is None:
                ex["weight_note"] = ex["weight_note"] or "Pick a weight you can lift for every rep with good form."
                notes.append(f"{ex['name']}: no logged weight yet, so no specific load is prescribed.")
                ex["weight_kg"] = None
            elif ex["weight_kg"] > best + MAX_WEIGHT_INCREASE_KG:
                notes.append(f"{ex['name']}: load limited to {best + MAX_WEIGHT_INCREASE_KG:g} kg "
                             f"(your best logged is {best:g} kg).")
                ex["weight_kg"] = best + MAX_WEIGHT_INCREASE_KG
        kept.append(ex)

    if len(kept) > max_exercises:
        notes.append(f"Trimmed to {max_exercises} exercises to keep volume appropriate.")
        kept = kept[:max_exercises]
    while sum(e["sets"] for e in kept) > max_total and kept:
        biggest = max(kept, key=lambda e: e["sets"])
        if biggest["sets"] <= 2:
            kept.pop()
        else:
            biggest["sets"] -= 1
        if "Total sets reduced" not in " ".join(notes):
            notes.append(f"Total sets reduced to stay within {max_total} for {level} level.")

    safe = dict(day)
    safe["type"] = day_type
    safe["exercises"] = kept if day_type == "workout" else (kept or ([] if day_type == "rest" else RECOVERY_DAY["exercises"]))
    if day_type == "workout" and not kept:
        notes.append("No suitable exercises remained after safety checks, so this became a recovery day.")
        return _recovery_day(day), notes

    try:
        preferred = int(float(profile.get("workout_duration_minutes") or 0))
    except ValueError:
        preferred = 0
    safe["warmup"] = [str(w)[:120] for w in (day.get("warmup") or [])][:5] or (DEFAULT_WARMUP if safe["exercises"] else [])
    safe["cooldown"] = [str(c)[:120] for c in (day.get("cooldown") or [])][:5] or (DEFAULT_COOLDOWN if safe["exercises"] else [])
    if safe["exercises"] and not day.get("warmup"):
        notes.append("Added a standard warm-up.")
    safe["estimated_duration_minutes"] = estimate_duration_minutes(safe)
    if preferred and day_type == "workout":
        while safe["estimated_duration_minutes"] > preferred * 1.2 and len(safe["exercises"]) > 2:
            removed = safe["exercises"].pop()
            notes.append(f"Dropped {removed['name']} to fit your {preferred}-minute session.")
            safe["estimated_duration_minutes"] = estimate_duration_minutes(safe)
    return safe, notes


def _recovery_day(day: dict) -> dict:
    out = dict(day)
    out.update({k: (list(v) if isinstance(v, list) else v) for k, v in RECOVERY_DAY.items()})
    out["exercises"] = [dict(e) for e in RECOVERY_DAY["exercises"]]
    out["estimated_duration_minutes"] = 35
    return out


def apply_week_safety(days: list[dict], profile: dict, recovery: dict, best_weights: dict[str, float],
                      start: date) -> tuple[list[dict], list[str]]:
    notes: list[str] = []
    level = experience_level(profile)
    try:
        availability = int(profile.get("workout_days_per_week") or 0)
    except ValueError:
        availability = 0
    min_rest = 2 if level == "beginner" else 1
    max_workouts = min(availability or (7 - min_rest), 7 - min_rest)

    # exactly 7 days with correct dates
    by_num = {}
    for d in days:
        try:
            n = int(d.get("day_number"))
        except (TypeError, ValueError):
            continue
        if 1 <= n <= 7 and n not in by_num:
            by_num[n] = d
    normalized = []
    for n in range(1, 8):
        d = dict(by_num.get(n) or {"type": "rest", "focus": "Rest", "exercises": [], "explanation": "Rest day."})
        d["day_number"] = n
        d["date"] = (start + timedelta(days=n - 1)).isoformat()
        normalized.append(d)
    if len(by_num) < 7:
        notes.append("Missing days in the AI plan were filled with rest days.")

    # Day 1 inherits current recovery state; later days start fresh except pain.
    out = []
    prev_groups: set[str] = set()
    for i, d in enumerate(normalized):
        rec = recovery if i == 0 else {"pain_reported": recovery.get("pain_reported") and i < 3,
                                       "sore_muscle_groups": recovery.get("sore_muscle_groups") if i < 2 else []}
        blocked = {g for g in prev_groups if g not in {"Core", "Cardio", "Flexibility", "Full Body"}}
        safe, day_notes = apply_day_safety(d, profile, rec, best_weights, blocked_groups=blocked)
        notes.extend(f"Day {i + 1}: {n}" for n in day_notes)
        prev_groups = {e["muscle_group"] for e in safe["exercises"] if e["sets"] >= 3} if safe["type"] == "workout" else set()
        out.append(safe)

    workouts = [d for d in out if d["type"] == "workout"]
    if len(workouts) > max_workouts:
        excess = len(workouts) - max_workouts
        # convert the workout days that follow the longest streaks first (from the end)
        for d in reversed(out):
            if excess == 0:
                break
            if d["type"] == "workout":
                converted = _recovery_day(d)
                converted["focus"] = "Recovery"
                converted["explanation"] = "Converted to recovery to respect weekly training limits."
                out[out.index(d)] = converted
                excess -= 1
        notes.append(f"Limited the week to {max_workouts} training days with recovery in between.")
    for d in out:
        d.setdefault("explanation", "")
        if d["type"] == "rest":
            d["exercises"] = []
            d["estimated_duration_minutes"] = 0
    return out, notes
