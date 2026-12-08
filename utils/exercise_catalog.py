"""Canonical exercise names, categories, measurement kinds and MET values.

The catalog keeps names consistent across logs so that analytics never treats
"pushups", "push ups" and "Push-ups" as different exercises. Unknown exercises
are still accepted; they simply get a title-cased name and a validated category.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional

CATEGORIES = [
    "Chest", "Back", "Shoulders", "Arms", "Legs", "Core",
    "Cardio", "Full Body", "Flexibility", "Other",
]
REST_CATEGORY = "Rest"
REST_EXERCISE_NAME = "Rest Day"

# kind: reps (bodyweight reps), weighted (reps + optional load), timed (hold), cardio (distance/duration)
@dataclass(frozen=True)
class ExerciseInfo:
    name: str
    category: str
    kind: str
    met: Optional[float]
    aliases: tuple[str, ...] = ()


_CATALOG: list[ExerciseInfo] = [
    # Chest
    ExerciseInfo("Push-ups", "Chest", "reps", 3.8, ("pushup", "push up", "press up", "pressup")),
    ExerciseInfo("Bench Press", "Chest", "weighted", 5.0, ("barbell bench press", "bench")),
    ExerciseInfo("Dumbbell Press", "Chest", "weighted", 5.0, ("dumbbell bench press", "db press", "dumbbell chest press")),
    ExerciseInfo("Incline Dumbbell Press", "Chest", "weighted", 5.0, ("incline db press", "incline press", "incline bench press")),
    ExerciseInfo("Chest Fly", "Chest", "weighted", 3.5, ("dumbbell fly", "chest flies", "pec fly")),
    # Back
    ExerciseInfo("Pull-ups", "Back", "reps", 8.0, ("pullup", "pull up")),
    ExerciseInfo("Chin-ups", "Back", "reps", 8.0, ("chinup", "chin up")),
    ExerciseInfo("Dumbbell Rows", "Back", "weighted", 5.0, ("dumbbell row", "db row", "one arm row", "bent over row")),
    ExerciseInfo("Lat Pulldowns", "Back", "weighted", 5.0, ("lat pulldown", "pulldown", "lat pull down")),
    ExerciseInfo("Deadlifts", "Back", "weighted", 6.0, ("deadlift", "romanian deadlift", "rdl")),
    ExerciseInfo("Seated Cable Rows", "Back", "weighted", 5.0, ("cable row", "seated row")),
    # Shoulders
    ExerciseInfo("Shoulder Press", "Shoulders", "weighted", 5.0, ("overhead press", "military press", "dumbbell shoulder press", "ohp")),
    ExerciseInfo("Lateral Raises", "Shoulders", "weighted", 3.5, ("lateral raise", "side raise", "side lateral raise")),
    ExerciseInfo("Front Raises", "Shoulders", "weighted", 3.5, ("front raise",)),
    # Arms
    ExerciseInfo("Dumbbell Curls", "Arms", "weighted", 3.5, ("dumbbell curl", "bicep curl", "biceps curl", "db curl", "curls", "curl")),
    ExerciseInfo("Hammer Curls", "Arms", "weighted", 3.5, ("hammer curl",)),
    ExerciseInfo("Triceps Extensions", "Arms", "weighted", 3.5, ("tricep extension", "triceps extension", "overhead extension", "skull crusher")),
    ExerciseInfo("Dips", "Arms", "reps", 5.0, ("dip", "bench dip", "tricep dip")),
    # Legs
    ExerciseInfo("Squats", "Legs", "reps", 5.0, ("squat", "bodyweight squat", "air squat")),
    ExerciseInfo("Goblet Squats", "Legs", "weighted", 5.0, ("goblet squat", "dumbbell squat")),
    ExerciseInfo("Lunges", "Legs", "reps", 4.0, ("lunge", "walking lunge", "reverse lunge")),
    ExerciseInfo("Leg Press", "Legs", "weighted", 5.0, ("leg press machine",)),
    ExerciseInfo("Calf Raises", "Legs", "reps", 3.0, ("calf raise",)),
    # Core
    ExerciseInfo("Plank", "Core", "timed", 3.8, ("planks", "front plank", "forearm plank")),
    ExerciseInfo("Side Plank", "Core", "timed", 3.8, ("side planks",)),
    ExerciseInfo("Crunches", "Core", "reps", 3.8, ("crunch",)),
    ExerciseInfo("Sit-ups", "Core", "reps", 3.8, ("situp", "sit up")),
    ExerciseInfo("Leg Raises", "Core", "reps", 3.8, ("leg raise", "lying leg raise", "hanging leg raise")),
    # Full body
    ExerciseInfo("Burpees", "Full Body", "reps", 8.0, ("burpee",)),
    ExerciseInfo("Jumping Jacks", "Cardio", "reps", 7.7, ("jumping jack", "star jumps")),
    # Cardio
    ExerciseInfo("Walking", "Cardio", "cardio", 3.5, ("walk", "walked", "brisk walk", "brisk walking", "morning walk", "evening walk")),
    ExerciseInfo("Running", "Cardio", "cardio", None, ("run", "ran", "jog", "jogging", "jogged")),
    ExerciseInfo("Cycling", "Cardio", "cardio", 7.5, ("cycle", "bike", "biking", "bicycle", "cycled")),
    ExerciseInfo("Skipping", "Cardio", "cardio", 11.0, ("skip", "jump rope", "rope skipping", "skipping rope")),
    ExerciseInfo("Swimming", "Cardio", "cardio", 7.0, ("swim", "swam")),
    ExerciseInfo("Stair Climbing", "Cardio", "cardio", 8.0, ("stairs", "stair climb")),
    # Flexibility
    ExerciseInfo("Stretching", "Flexibility", "cardio", 2.3, ("stretch", "stretches", "mobility")),
    ExerciseInfo("Yoga", "Flexibility", "cardio", 2.5, ()),
]

CARDIO_DISTANCE_EXERCISES = {"Walking", "Running", "Cycling", "Swimming"}


def _key(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


_LOOKUP: dict[str, ExerciseInfo] = {}
for _info in _CATALOG:
    for _alias in (_info.name, *_info.aliases):
        _LOOKUP[_key(_alias)] = _info

_CATEGORY_ALIASES = {
    "biceps": "Arms", "triceps": "Arms", "arm": "Arms", "abs": "Core", "abdominals": "Core",
    "leg": "Legs", "glutes": "Legs", "quads": "Legs", "hamstrings": "Legs", "calves": "Legs",
    "shoulder": "Shoulders", "delts": "Shoulders", "lats": "Back", "upper back": "Back",
    "lower back": "Back", "pecs": "Chest", "fullbody": "Full Body", "full body": "Full Body",
    "conditioning": "Cardio", "endurance": "Cardio", "mobility": "Flexibility",
    "stretching": "Flexibility", "rest": REST_CATEGORY,
}


def lookup(name: str) -> Optional[ExerciseInfo]:
    if not name:
        return None
    key = _key(name)
    if key in _LOOKUP:
        return _LOOKUP[key]
    # tolerate simple plurals and "s" variations
    for candidate in (key.rstrip("s"), key + "s", key.rstrip("es")):
        if candidate in _LOOKUP:
            return _LOOKUP[candidate]
    return None


def canonical_name(name: str) -> str:
    info = lookup(name)
    if info:
        return info.name
    cleaned = re.sub(r"\s+", " ", name.strip())
    return " ".join(w if w.isupper() else w.capitalize() for w in cleaned.split(" "))[:60]


def normalize_category(category: Optional[str]) -> Optional[str]:
    if not category:
        return None
    text = category.strip()
    for c in CATEGORIES + [REST_CATEGORY]:
        if text.lower() == c.lower():
            return c
    return _CATEGORY_ALIASES.get(text.lower())


def kind_for(name: str, category: Optional[str] = None) -> str:
    info = lookup(name)
    if info:
        return info.kind
    if category == "Cardio":
        return "cardio"
    return "unknown"


def all_exercise_names() -> list[str]:
    return [i.name for i in _CATALOG]


def catalog_by_category() -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for info in _CATALOG:
        out.setdefault(info.category, []).append(info.name)
    return out
