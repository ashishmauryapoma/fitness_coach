"""Derived/AI data: summaries, progress, plans, recommendations, PRs and wellness."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from typing import Optional
from zoneinfo import ZoneInfo

from database import schema
from database.exercise_repository import as_float, as_int, new_id
from utils.date_utils import parse_iso_date


class ProgressRepository:
    def __init__(self, backend, tz: ZoneInfo):
        self.backend = backend
        self.tz = tz

    def _now(self) -> str:
        return datetime.now(self.tz).isoformat(timespec="seconds")

    def _upsert(self, sheet: str, user_id: int, key_field: str, key_value: str, row: dict) -> None:
        row = dict(row, User_ID=user_id, Updated_At=self._now())
        for existing in self.backend.get_rows(sheet):
            if as_int(existing.get("User_ID")) == user_id and str(existing.get(key_field)) == key_value:
                self.backend.update_row_fields(sheet, existing["_row"], {k: v for k, v in row.items() if k != key_field})
                return
        self.backend.append_rows(sheet, [row])

    # ---- summaries (derived data; safe to recompute/update) -------------------------
    def upsert_daily_summary(self, user_id: int, row: dict) -> None:
        self._upsert(schema.DAILY_SUMMARY, user_id, "Date", row["Date"], row)

    def upsert_weekly(self, user_id: int, row: dict) -> None:
        self._upsert(schema.WEEKLY_PROGRESS, user_id, "Week_Start", row["Week_Start"], row)

    def upsert_monthly(self, user_id: int, row: dict) -> None:
        self._upsert(schema.MONTHLY_PROGRESS, user_id, "Month", row["Month"], row)

    # ---- plans & recommendations (append-only) -----------------------------------
    def save_plan(self, user_id: int, plan: dict, model: str) -> str:
        plan_id = new_id("PLAN")
        created = self._now()
        rows = []
        for day in plan["days"]:
            rows.append({
                "Plan_ID": plan_id, "User_ID": user_id, "Created_At": created,
                "Week_Start": plan["days"][0]["date"], "Day_Number": day["day_number"], "Date": day["date"],
                "Day_Type": day["type"], "Focus": day.get("focus", ""),
                "Exercises_JSON": json.dumps(day.get("exercises", []), ensure_ascii=False),
                "Warmup": " | ".join(day.get("warmup", [])), "Cooldown": " | ".join(day.get("cooldown", [])),
                "Estimated_Duration_Min": day.get("estimated_duration_minutes"),
                "Explanation": day.get("explanation", ""),
                "Safety_Adjustments": " | ".join(plan.get("safety_adjustments", [])), "Model": model,
            })
        self.backend.append_rows(schema.WORKOUT_PLANS, rows)
        return plan_id

    def latest_plan(self, user_id: int) -> list[dict]:
        rows = [r for r in self.backend.get_rows(schema.WORKOUT_PLANS) if as_int(r.get("User_ID")) == user_id]
        if not rows:
            return []
        latest_id = max(rows, key=lambda r: (str(r.get("Created_At")), r["_row"]))["Plan_ID"]
        return sorted([r for r in rows if r["Plan_ID"] == latest_id], key=lambda r: as_int(r.get("Day_Number")) or 0)

    def save_recommendation(self, user_id: int, rec_type: str, for_date: date, plan: dict,
                            data_basis: dict, model: str) -> str:
        rec_id = new_id("REC")
        self.backend.append_rows(schema.AI_RECOMMENDATIONS, [{
            "Rec_ID": rec_id, "User_ID": user_id, "Created_At": self._now(), "For_Date": for_date.isoformat(),
            "Rec_Type": rec_type, "Exercises_JSON": json.dumps(plan.get("exercises", []), ensure_ascii=False),
            "Reasoning": plan.get("reasoning", ""), "Safety_Adjustments": " | ".join(plan.get("safety_adjustments", [])),
            "Data_Basis": json.dumps(data_basis, ensure_ascii=False, default=str), "Model": model,
        }])
        return rec_id

    # ---- personal records (append-only history) ---------------------------------
    def add_personal_records(self, user_id: int, records: list[dict]) -> None:
        if not records:
            return
        created = self._now()
        self.backend.append_rows(schema.PERSONAL_RECORDS, [{
            "Record_ID": new_id("PR"), "User_ID": user_id, "Record_Type": r["type"], "Exercise_Name": r["exercise"],
            "Value": r["value"], "Unit": r["unit"], "Achieved_Date": r["date"].isoformat(),
            "Log_ID": r.get("log_id", ""), "Previous_Value": r.get("previous"), "Created_At": created,
        } for r in records])

    def personal_records(self, user_id: int) -> dict[tuple[str, str], dict]:
        """Latest stored record per (type, exercise)."""
        out: dict[tuple[str, str], dict] = {}
        rows = [r for r in self.backend.get_rows(schema.PERSONAL_RECORDS) if as_int(r.get("User_ID")) == user_id]
        rows.sort(key=lambda r: (str(r.get("Created_At")), r["_row"]))
        for r in rows:
            out[(str(r["Record_Type"]), str(r["Exercise_Name"]))] = {
                "type": str(r["Record_Type"]), "exercise": str(r["Exercise_Name"]), "value": as_float(r.get("Value")),
                "unit": str(r.get("Unit", "")), "date": parse_iso_date(r.get("Achieved_Date")),
                "log_id": str(r.get("Log_ID", "")),
            }
        return out

    # ---- wellness (fatigue / soreness / pain reports) -----------------------------
    def add_wellness(self, user_id: int, on_date: date, fatigue: Optional[int], sore_groups: list[str],
                     pain: bool, notes: str) -> None:
        now = self._now()
        self.backend.append_rows(schema.WELLNESS_LOGS, [{
            "Entry_ID": new_id("WL", on_date), "User_ID": user_id, "Date": on_date.isoformat(), "Timestamp": now,
            "Fatigue_Level": fatigue, "Sore_Muscle_Groups": ", ".join(sore_groups), "Pain_Reported": pain,
            "Notes": notes, "Created_At": now,
        }])

    def wellness_since(self, user_id: int, since: date) -> list[dict]:
        out = []
        for r in self.backend.get_rows(schema.WELLNESS_LOGS):
            d = parse_iso_date(r.get("Date"))
            if as_int(r.get("User_ID")) != user_id or d is None or d < since:
                continue
            out.append({
                "date": d, "fatigue": as_int(r.get("Fatigue_Level")),
                "sore_groups": [s.strip() for s in str(r.get("Sore_Muscle_Groups", "")).split(",") if s.strip()],
                "pain": str(r.get("Pain_Reported")).upper() == "TRUE", "notes": str(r.get("Notes", "")),
            })
        return sorted(out, key=lambda x: x["date"])

    def recent_wellness(self, user_id: int, today: date, days: int = 3) -> list[dict]:
        return self.wellness_since(user_id, today - timedelta(days=days - 1))
