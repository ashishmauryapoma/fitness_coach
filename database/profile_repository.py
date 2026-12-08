"""Fitness profile storage. Append-only key/value rows: the latest value per field
wins, and older rows form a history (used e.g. for body-weight charts)."""
from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from datetime import date, datetime
from typing import Optional
from zoneinfo import ZoneInfo

from database.exercise_repository import as_int
from database.schema import FITNESS_PROFILE
from utils.date_utils import parse_iso_datetime
from utils.validators import validate_profile_value


@dataclass(frozen=True)
class ProfileField:
    label: str
    prompt: str
    personal: bool  # personal fields are never pre-filled


PROFILE_FIELDS: "OrderedDict[str, ProfileField]" = OrderedDict([
    ("age", ProfileField("Age", "Send your age in years (e.g. 19).", True)),
    ("height_cm", ProfileField("Height", "Send your height in cm (e.g. 172) or feet/inches (e.g. 5'8\").", True)),
    ("weight_kg", ProfileField("Weight", "Send your body weight (e.g. 64 or 64 kg or 141 lb).", True)),
    ("experience", ProfileField("Fitness experience", "Choose beginner, intermediate or advanced.", True)),
    ("goals", ProfileField("Fitness goals", "Describe your fitness goals.", False)),
    ("workout_days_per_week", ProfileField("Workout days / week", "How many days per week can you train? (1-7)", True)),
    ("workout_duration_minutes", ProfileField("Workout duration", "Preferred workout length in minutes (e.g. 45).", True)),
    ("environment", ProfileField("Workout environment", "Where do you train? (e.g. home and public gym)", False)),
    ("equipment", ProfileField("Available equipment", "List your available equipment.", False)),
    ("preferences", ProfileField("Exercise preferences", "Exercises you enjoy or want to avoid.", True)),
    ("limitations", ProfileField("Injuries / limitations", "Any injuries or physical limitations? Send 'none' if none.", True)),
    ("current_performance", ProfileField("Current performance", "Describe your current level (e.g. max 20 push-ups, 5 km in 35 min).", True)),
    ("daily_report", ProfileField("Daily report", "Send 'on' or 'off' for the automatic evening report.", False)),
])

# Initial configuration from the project brief. Personal details are deliberately not pre-filled.
DEFAULT_PROFILE = {
    "goals": "General fitness, muscle building, stamina improvement and weight management",
    "environment": "Home and public gym",
    "equipment": "Dumbbells and public gym equipment",
    "daily_report": "on",
}


class ProfileRepository:
    def __init__(self, backend, tz: ZoneInfo):
        self.backend = backend
        self.tz = tz

    def _rows(self, user_id: int) -> list[dict]:
        rows = [r for r in self.backend.get_rows(FITNESS_PROFILE) if as_int(r.get("User_ID")) == user_id]
        rows.sort(key=lambda r: (str(r.get("Updated_At", "")), r.get("_row", 0)))
        return rows

    def get(self, user_id: int) -> dict:
        profile = dict(DEFAULT_PROFILE)
        for row in self._rows(user_id):
            field = str(row.get("Field", ""))
            if field in PROFILE_FIELDS:
                profile[field] = str(row.get("Value", ""))
        return profile

    def set_field(self, user_id: int, field: str, raw_value: str) -> str:
        if field not in PROFILE_FIELDS:
            raise KeyError(field)
        value = validate_profile_value(field, raw_value)
        self.backend.append_rows(FITNESS_PROFILE, [{
            "User_ID": user_id, "Field": field, "Value": value,
            "Updated_At": datetime.now(self.tz).isoformat(timespec="seconds"),
        }])
        return value

    def history(self, user_id: int, field: str) -> list[tuple[date, str]]:
        out = []
        for row in self._rows(user_id):
            if row.get("Field") == field:
                ts = parse_iso_datetime(row.get("Updated_At"))
                if ts:
                    out.append((ts.date(), str(row.get("Value"))))
        return out

    @staticmethod
    def missing_personal_fields(profile: dict) -> list[str]:
        important = ["age", "height_cm", "weight_kg", "experience", "workout_days_per_week", "workout_duration_minutes"]
        return [f for f in important if not profile.get(f)]

    @staticmethod
    def number(profile: dict, field: str) -> Optional[float]:
        try:
            return float(profile.get(field)) if profile.get(field) not in (None, "") else None
        except ValueError:
            return None
