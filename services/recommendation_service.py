"""Reports (summary/weekly/monthly/progress) and AI coaching (next day, 7-day plan,
alternatives). Statistics are computed in Python; Gemini interprets and plans."""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Optional

from ai.fitness_analyzer import FitnessAnalyzer
from ai.gemini_client import GeminiError
from ai.workout_planner import WorkoutPlanner
from analytics import calculations as calc
from analytics import progress
from bot import messages as msg
from database.exercise_repository import ExerciseRepository
from database.profile_repository import PROFILE_FIELDS, ProfileRepository
from database.progress_repository import ProgressRepository
from utils.date_utils import month_bounds, week_bounds

logger = logging.getLogger(__name__)


class RecommendationService:
    def __init__(self, planner: WorkoutPlanner, analyzer: FitnessAnalyzer, exercises: ExerciseRepository,
                 progress_repo: ProgressRepository, profiles: ProfileRepository, tz):
        self.planner = planner
        self.analyzer = analyzer
        self.exercises = exercises
        self.progress = progress_repo
        self.profiles = profiles
        self.tz = tz

    def today(self) -> date:
        return datetime.now(self.tz).date()

    # ---- context for planning ---------------------------------------------------------
    def build_context(self, user_id: int, user_note: str = "", as_of: Optional[date] = None) -> dict:
        today = as_of or self.today()
        profile = self.profiles.get(user_id)
        records = self.exercises.list(user_id, today - timedelta(days=60), today)
        ex = calc.exercise_records(records)
        wellness = self.progress.recent_wellness(user_id, today, days=3)
        last30 = progress.period_stats(records, today - timedelta(days=29), today)
        best_weights = {}
        for r in ex:
            if r.get("weight_kg"):
                best_weights[r["name"]] = max(best_weights.get(r["name"], 0), r["weight_kg"])
        logged_days_30 = last30["active_days"]
        return {
            "today": today.isoformat(),
            "profile": profile,
            "missing_profile_fields": [PROFILE_FIELDS[f].label for f in ProfileRepository.missing_personal_fields(profile)],
            "last_7_days_log": progress.history_digest(records, today - timedelta(days=6), today),
            "last_30_days_stats": {k: v for k, v in last30.items() if k not in {"start", "end"}},
            "previous_session_intensity": _last_session(ex),
            "recovery": progress.recovery_status(records, wellness, today),
            "recent_wellness_reports": [dict(w, date=w["date"].isoformat()) for w in wellness],
            "personal_records": [
                {"exercise": p["exercise"], "type": p["type"], "value": p["value"], "unit": p["unit"]}
                for p in calc.compute_personal_records(ex).values()],
            "best_weights": best_weights,
            "user_note": msg_safe(user_note),
            "data_basis": {"logged_days_last_30": logged_days_30, "records_last_60": len(ex)},
        }

    @staticmethod
    def limitations(context: dict) -> list[str]:
        out = []
        days = context["data_basis"]["logged_days_last_30"]
        if days == 0:
            out.append("No workouts logged in the last 30 days, so this is a conservative plan based on your "
                       "profile only. Log a few sessions and recommendations will adapt to your actual performance.")
        elif days < 4:
            out.append(f"Only {days} workout day(s) logged in the last 30 days — progression advice is limited.")
        if context["missing_profile_fields"]:
            out.append("Profile incomplete (" + ", ".join(context["missing_profile_fields"]) +
                       "). Missing experience is treated as beginner. Update with /editprofile.")
        return out

    # ---- coaching -----------------------------------------------------------------------
    def next_day(self, user_id: int, note: str = "", for_date: Optional[date] = None) -> tuple[str, dict]:
        for_date = for_date or self.today() + timedelta(days=1)
        context = self.build_context(user_id, note)
        plan = self.planner.next_day(context, for_date)
        rec_type = "recovery" if plan["type"] != "workout" else "next_day"
        try:
            self.progress.save_recommendation(user_id, rec_type, for_date, plan, context["data_basis"], self.planner.model)
        except Exception:  # noqa: BLE001 - delivering the plan matters more than storing it
            logger.exception("Failed to store recommendation")
        return msg.next_day_message(plan, self.limitations(context)), plan

    def seven_day(self, user_id: int, note: str = "") -> str:
        start = self.today() + timedelta(days=1)
        context = self.build_context(user_id, note)
        plan = self.planner.seven_day(context, start)
        try:
            self.progress.save_plan(user_id, plan, self.planner.model)
        except Exception:  # noqa: BLE001
            logger.exception("Failed to store plan")
        return msg.week_plan_message(plan, self.limitations(context))

    def alternatives(self, user_id: int, exercise: str, reason: str = "") -> str:
        context = self.build_context(user_id)
        alts = self.planner.alternatives(exercise, reason, context)
        return msg.alternatives_message(exercise, alts)

    # ---- reports ------------------------------------------------------------------------
    def today_summary(self, user_id: int, with_ai: bool = True) -> str:
        today = self.today()
        records = self.exercises.list(user_id, today - timedelta(days=7), today)
        weight = ProfileRepository.number(self.profiles.get(user_id), "weight_kg")
        summary = progress.day_summary(records, today, weight)
        try:
            self.progress.upsert_daily_summary(user_id, progress.daily_summary_row(summary))
        except Exception:  # noqa: BLE001
            logger.exception("Failed to update daily summary")
        ai_text = None
        if with_ai and summary["records"]:
            week = progress.period_stats(records, today - timedelta(days=7), today - timedelta(days=1))
            ai_text = self.analyzer.interpret("today", {
                "today": {k: v for k, v in summary.items() if k != "records"},
                "today_log": progress.history_digest(records, today, today),
                "previous_7_days": week}, self.profiles.get(user_id),
                "Give a short (max 80 words) comment on today's session.")
        return msg.summary_message(summary, ai_text)

    def weekly(self, user_id: int) -> str:
        today = self.today()
        week_start, week_end = week_bounds(today)
        records = self.exercises.list(user_id, week_start - timedelta(days=7), week_end)
        profile = self.profiles.get(user_id)
        target = ProfileRepository.number(profile, "workout_days_per_week")
        report = progress.weekly_report(records, week_start, int(target) if target else None, today)
        ai_text = None
        if report["current"]["total_exercises"]:
            ai_text = self.analyzer.interpret("weekly", {k: v for k, v in report.items() if k != "weekly_reps"}, profile)
        cur = report["current"]
        try:
            self.progress.upsert_weekly(user_id, {
                "Week_Start": week_start.isoformat(), "Week_End": week_end.isoformat(),
                "Total_Workouts": cur["active_days"], "Total_Distance": cur["total_distance_km"],
                "Total_Exercise_Duration": cur["total_duration_min"], "Total_Repetitions": cur["total_reps"],
                "Exercise_Frequency": ", ".join(f"{k}: {v}" for k, v in cur["frequency"].items()),
                "Performance_Changes": " | ".join(progress.format_change(c) for c in report["changes"]),
                "AI_Analysis": ai_text or "", "Consistency_Percent": report["consistency"]["percent_of_week"],
            })
        except Exception:  # noqa: BLE001
            logger.exception("Failed to store weekly progress")
        return msg.weekly_message(report, ai_text)

    def monthly(self, user_id: int) -> str:
        today = self.today()
        start, end = month_bounds(today)
        records = self.exercises.list(user_id, start - timedelta(days=40), end)
        profile = self.profiles.get(user_id)
        report = progress.monthly_report(records, start, today)
        prs = [p for p in self.progress.personal_records(user_id).values() if p["date"] and start <= p["date"] <= end]
        ai_text = None
        if report["current"]["total_exercises"]:
            ai_text = self.analyzer.interpret("monthly", report, profile)
        cur = report["current"]
        try:
            self.progress.upsert_monthly(user_id, {
                "Month": report["month"], "Month_Start": start.isoformat(), "Month_End": end.isoformat(),
                "Active_Days": cur["active_days"], "Total_Exercises": cur["total_exercises"],
                "Total_Distance": cur["total_distance_km"], "Total_Exercise_Duration": cur["total_duration_min"],
                "Total_Repetitions": cur["total_reps"],
                "Exercise_Frequency": ", ".join(f"{k}: {v}" for k, v in cur["frequency"].items()),
                "Performance_Changes": " | ".join(progress.format_change(c) for c in report["changes"]),
                "Personal_Records_Set": len(prs), "AI_Analysis": ai_text or "",
            })
        except Exception:  # noqa: BLE001
            logger.exception("Failed to store monthly progress")
        return msg.monthly_message(report, ai_text, len(prs))

    def long_term(self, user_id: int) -> str:
        today = self.today()
        records = self.exercises.list(user_id)
        lt = progress.long_term_progress(records, today)
        ai_text = None
        if lt.get("has_data"):
            stats = dict(lt, personal_records=list(calc.compute_personal_records(records).values()))
            ai_text = self.analyzer.interpret("long-term", stats, self.profiles.get(user_id))
        return msg.progress_message(lt, ai_text)


def _last_session(records: list[dict]) -> Optional[dict]:
    if not records:
        return None
    last_day = max(r["date"] for r in records)
    day = [r for r in records if r["date"] == last_day]
    return {"date": last_day.isoformat(), "exercises": len(day),
            "total_sets": sum(r.get("sets") or 1 for r in day),
            "total_reps": sum(r.get("total_reps") or 0 for r in day),
            "muscle_groups": sorted({r["category"] for r in day})}


def msg_safe(text: str) -> str:
    return (text or "").strip()[:300]


__all__ = ["RecommendationService", "GeminiError"]
