"""Validation and normalisation of exercise data and profile values.

Gemini only *extracts* raw values and units. Everything that touches stored
numbers — unit conversion, set expansion, totals, plausibility checks — happens
here in deterministic Python so stored data stays accurate.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from typing import Any, Optional

from utils import exercise_catalog as catalog

# ---- limits -----------------------------------------------------------------
MAX_SETS = 30
MAX_REPS_PER_SET = 1000
MAX_WEIGHT_KG = 500.0
MAX_DISTANCE_KM = 300.0
MAX_DURATION_MIN = 24 * 60
MAX_NOTES_LEN = 300

# speed sanity limits (km/h) — values above these trigger a clarification question
SPEED_LIMITS_KMH = {"Walking": 10.0, "Running": 25.0, "Cycling": 60.0, "Swimming": 8.0}

WEIGHT_UNITS = {"kg": 1.0, "kgs": 1.0, "kilogram": 1.0, "kilograms": 1.0,
                "lb": 0.45359237, "lbs": 0.45359237, "pound": 0.45359237, "pounds": 0.45359237}
DISTANCE_UNITS = {"km": 1.0, "kms": 1.0, "kilometer": 1.0, "kilometers": 1.0, "kilometre": 1.0, "kilometres": 1.0,
                  "m": 0.001, "meter": 0.001, "meters": 0.001, "metre": 0.001, "metres": 0.001,
                  "mi": 1.609344, "mile": 1.609344, "miles": 1.609344}
DURATION_UNITS = {"s": 1 / 60, "sec": 1 / 60, "secs": 1 / 60, "second": 1 / 60, "seconds": 1 / 60,
                  "min": 1.0, "mins": 1.0, "minute": 1.0, "minutes": 1.0,
                  "h": 60.0, "hr": 60.0, "hrs": 60.0, "hour": 60.0, "hours": 60.0}


class ValidationError(ValueError):
    pass


@dataclass
class ExerciseEntry:
    name: str
    category: str
    date: date
    sets: Optional[int] = None
    reps_per_set: Optional[list[int]] = None
    total_reps: Optional[int] = None
    weight_kg: Optional[float] = None
    distance_km: Optional[float] = None
    duration_minutes: Optional[float] = None
    notes: str = ""
    assumptions: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        data = asdict(self)
        data["date"] = self.date.isoformat()
        return data

    @classmethod
    def from_dict(cls, data: dict) -> "ExerciseEntry":
        data = dict(data)
        data["date"] = date.fromisoformat(data["date"])
        return cls(**data)


@dataclass
class NormalizationResult:
    entry: Optional[ExerciseEntry]
    questions: list[str] = field(default_factory=list)


# ---- primitive coercion -------------------------------------------------------
def to_number(value: Any) -> Optional[float]:
    if value is None or value == "" or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace(",", ".")
    try:
        return float(text)
    except ValueError:
        return None


def to_positive_int(value: Any) -> Optional[int]:
    number = to_number(value)
    if number is None:
        return None
    if number <= 0 or not float(number).is_integer():
        raise ValidationError(f"expected a positive whole number, got {value!r}")
    return int(number)


def convert_weight(value: Any, unit: Optional[str]) -> Optional[float]:
    number = to_number(value)
    if number is None:
        return None
    factor = WEIGHT_UNITS.get((unit or "kg").strip().lower())
    if factor is None:
        raise ValidationError(f"unknown weight unit {unit!r}")
    return round(number * factor, 2)


def convert_distance(value: Any, unit: Optional[str]) -> Optional[float]:
    number = to_number(value)
    if number is None:
        return None
    if not unit:
        raise ValidationError("distance unit missing")
    factor = DISTANCE_UNITS.get(unit.strip().lower())
    if factor is None:
        raise ValidationError(f"unknown distance unit {unit!r}")
    return round(number * factor, 3)


def convert_duration(value: Any, unit: Optional[str]) -> Optional[float]:
    number = to_number(value)
    if number is None:
        return None
    if not unit:
        raise ValidationError("duration unit missing")
    factor = DURATION_UNITS.get(unit.strip().lower())
    if factor is None:
        raise ValidationError(f"unknown duration unit {unit!r}")
    return round(number * factor, 2)


def sanitize_text(text: Any, max_len: int = MAX_NOTES_LEN) -> str:
    if text is None:
        return ""
    cleaned = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", str(text)).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    # Prevent spreadsheet formula injection if the sheet is ever exported/re-entered.
    if cleaned[:1] in {"=", "+", "@"}:
        cleaned = "'" + cleaned
    return cleaned[:max_len]


# ---- exercise normalisation ---------------------------------------------------
def normalize_exercise(raw: dict, default_date: date, today: date, max_age_days: int = 365) -> NormalizationResult:
    """Turn one raw parser item into a validated ExerciseEntry, or clarification questions."""
    questions: list[str] = []
    assumptions: list[str] = []

    raw_name = str(raw.get("name") or "").strip()
    if not raw_name:
        return NormalizationResult(None, ["Which exercise did you do?"])
    name = catalog.canonical_name(raw_name)
    info = catalog.lookup(name)
    category = info.category if info else (catalog.normalize_category(raw.get("category")) or "Other")
    if category == catalog.REST_CATEGORY:
        category = "Other"
    kind = info.kind if info else catalog.kind_for(name, category)

    # date
    entry_date = default_date
    if raw.get("date"):
        parsed = _parse_date(raw.get("date"))
        if parsed is None:
            questions.append(f"Which date was the {name} session?")
        else:
            entry_date = parsed
    if entry_date > today:
        questions.append(f"The date for {name} ({entry_date.isoformat()}) is in the future. Which day did you do it?")
    elif entry_date < today - timedelta(days=max_age_days):
        questions.append(f"{name} is dated {entry_date.isoformat()}, which is more than {max_age_days} days ago. Is that correct?")

    # sets & reps
    sets = reps_per_set = total_reps = None
    try:
        sets = to_positive_int(raw.get("sets"))
        reps = to_positive_int(raw.get("reps"))
        rps_raw = raw.get("reps_per_set")
        rps = [to_positive_int(r) for r in rps_raw] if isinstance(rps_raw, list) and rps_raw else None
        if rps and any(r is None for r in rps):
            raise ValidationError("rep count missing")
    except ValidationError:
        return NormalizationResult(None, [f"I couldn't read the sets/reps for {name} clearly. How many sets and reps did you do?"])

    if rps:
        if sets is None or sets == len(rps):
            sets, reps_per_set = len(rps), rps
        elif len(rps) == 1:
            reps_per_set = rps * sets
        else:
            questions.append(f"For {name} you mentioned {sets} sets but {len(rps)} rep counts ({', '.join(map(str, rps))}). Which is right?")
    elif reps is not None:
        if sets is not None:
            reps_per_set = [reps] * sets
        else:
            # A bare total ("20 squats") is stored as a total only — we do not invent a set count.
            total_reps = reps
    if reps_per_set:
        total_reps = sum(reps_per_set)

    if sets is not None and sets > MAX_SETS:
        questions.append(f"{sets} sets of {name} seems unusually high. Could you double-check the number of sets?")
    if reps_per_set and max(reps_per_set) > MAX_REPS_PER_SET or (total_reps and total_reps > MAX_REPS_PER_SET * 5):
        questions.append(f"The rep count for {name} looks unusually high. Could you confirm it?")

    # weight / distance / duration
    weight_kg = distance_km = duration_min = None
    try:
        if to_number(raw.get("weight")) is not None:
            if not raw.get("weight_unit"):
                assumptions.append("weight unit assumed kg")
            weight_kg = convert_weight(raw.get("weight"), raw.get("weight_unit"))
    except ValidationError:
        questions.append(f"What unit was the {name} weight in — kg or lb?")
    try:
        distance_km = convert_distance(raw.get("distance"), raw.get("distance_unit"))
    except ValidationError:
        questions.append(f"For {name}, was the distance in km, metres or miles?")
    try:
        duration_min = convert_duration(raw.get("duration"), raw.get("duration_unit"))
    except ValidationError:
        questions.append(f"For {name}, was the time in seconds, minutes or hours?")

    if weight_kg is not None and not 0 < weight_kg <= MAX_WEIGHT_KG:
        questions.append(f"A weight of {weight_kg} kg for {name} looks wrong. What weight did you use?")
    if distance_km is not None and not 0 < distance_km <= MAX_DISTANCE_KM:
        questions.append(f"A distance of {distance_km} km for {name} looks wrong. Could you confirm it?")
    if duration_min is not None and not 0 < duration_min <= MAX_DURATION_MIN:
        questions.append(f"A duration of {duration_min} minutes for {name} looks wrong. Could you confirm it?")

    # required measurements by exercise kind — never invent missing values
    has_reps = total_reps is not None
    if not questions:
        if kind == "cardio" and distance_km is None and duration_min is None:
            questions.append(f"How far or how long did you do {name.lower()}? (e.g. 3 km or 30 minutes)")
        elif kind == "timed" and duration_min is None:
            questions.append(f"How long did you hold the {name.lower()}? (e.g. 60 seconds)")
        elif kind in {"reps", "weighted"} and not has_reps and duration_min is None:
            if sets is not None:
                questions.append(f"How many reps per set of {name} did you do?")
            else:
                questions.append(f"How many {name.lower()} did you do? (e.g. 3 sets of 12)")
        elif kind == "unknown" and not has_reps and distance_km is None and duration_min is None:
            questions.append(f"How many reps, how far or how long did you do {name}?")

    # plausibility of speed
    if distance_km and duration_min and name in SPEED_LIMITS_KMH:
        speed = distance_km / (duration_min / 60)
        if speed > SPEED_LIMITS_KMH[name]:
            questions.append(
                f"{distance_km:g} km in {duration_min:g} min is {speed:.1f} km/h, which is very fast for {name.lower()}. "
                f"Could you double-check the distance and time?"
            )

    if questions:
        return NormalizationResult(None, questions)

    notes = sanitize_text(raw.get("notes"))
    entry = ExerciseEntry(
        # For timed holds (planks) Duration is the hold time per set; sets = number of holds.
        name=name, category=category, date=entry_date, sets=sets,
        reps_per_set=reps_per_set, total_reps=total_reps, weight_kg=weight_kg,
        distance_km=distance_km, duration_minutes=duration_min, notes=notes, assumptions=assumptions,
    )
    return NormalizationResult(entry, [])


def _parse_date(value: Any) -> Optional[date]:
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except ValueError:
        return None


# ---- profile ----------------------------------------------------------------
EXPERIENCE_LEVELS = ("beginner", "intermediate", "advanced")


def _parse_height_cm(text: str) -> float:
    t = text.lower().replace(" ", "")
    ft = re.fullmatch(r"(\d)(?:'|ft|feet)(\d{1,2})?(?:\"|in|inches)?", t)
    if ft:
        cm = int(ft.group(1)) * 30.48 + int(ft.group(2) or 0) * 2.54
        return round(cm, 1)
    m = re.fullmatch(r"(\d+(?:\.\d+)?)(cm)?", t)
    if m:
        return float(m.group(1))
    m = re.fullmatch(r"(\d(?:\.\d+)?)m", t)
    if m:
        return round(float(m.group(1)) * 100, 1)
    raise ValidationError("Height must be in cm (e.g. 175) or feet/inches (e.g. 5'9\").")


def _parse_weight_kg(text: str) -> float:
    m = re.fullmatch(r"(\d+(?:[.,]\d+)?)\s*(kg|kgs|lb|lbs|pounds?)?", text.lower().strip())
    if not m:
        raise ValidationError("Weight must be a number, e.g. 68 or 68 kg or 150 lb.")
    return convert_weight(m.group(1), m.group(2) or "kg")  # type: ignore[return-value]


def validate_profile_value(field_name: str, raw: str) -> str:
    """Validate and normalise a profile value. Returns the string to store."""
    text = sanitize_text(raw, 500)
    if not text:
        raise ValidationError("Please send a value.")
    if field_name == "age":
        if not text.isdigit() or not 13 <= int(text) <= 100:
            raise ValidationError("Age must be a whole number between 13 and 100.")
        return str(int(text))
    if field_name == "height_cm":
        cm = _parse_height_cm(text)
        if not 100 <= cm <= 250:
            raise ValidationError("Height must be between 100 and 250 cm.")
        return f"{cm:g}"
    if field_name == "weight_kg":
        kg = _parse_weight_kg(text)
        if not 25 <= kg <= 300:
            raise ValidationError("Weight must be between 25 and 300 kg.")
        return f"{kg:g}"
    if field_name == "experience":
        value = text.lower()
        if value not in EXPERIENCE_LEVELS:
            raise ValidationError("Experience must be beginner, intermediate or advanced.")
        return value
    if field_name == "workout_days_per_week":
        if not text.isdigit() or not 1 <= int(text) <= 7:
            raise ValidationError("Workout days per week must be between 1 and 7.")
        return str(int(text))
    if field_name == "workout_duration_minutes":
        digits = re.sub(r"\s*(min|mins|minutes)$", "", text.lower())
        if not digits.isdigit() or not 10 <= int(digits) <= 240:
            raise ValidationError("Workout duration must be between 10 and 240 minutes.")
        return str(int(digits))
    if field_name == "daily_report":
        value = text.lower()
        if value not in {"on", "off"}:
            raise ValidationError("Daily report must be 'on' or 'off'.")
        return value
    if field_name == "limitations" and text.lower() in {"none", "no", "nil", "-"}:
        return "None"
    return text
