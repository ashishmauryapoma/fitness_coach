"""Daily evening report: built from Python stats + Gemini, sent once per day.

Two triggers (both idempotent through a persistent "sent" flag in Bot_State):
  * an in-process APScheduler job (ENABLE_SCHEDULER=true), and
  * POST /tasks/daily-report from an external cron (needed if the host sleeps).
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from typing import Optional

from ai.gemini_client import GeminiError
from analytics import calculations as calc
from analytics import progress
from bot import messages as msg
from bot.telegram_api import TelegramAPI, TelegramError
from database.profile_repository import ProfileRepository
from database.state_repository import StateRepository
from utils.date_utils import format_date, format_number, format_pace

logger = logging.getLogger(__name__)
REPORT_FLAG = "daily_report_sent"


class NotificationService:
    def __init__(self, config, telegram: TelegramAPI, state: StateRepository, recommendations, analyzer):
        self.config = config
        self.telegram = telegram
        self.state = state
        self.rec = recommendations
        self.analyzer = analyzer
        self._scheduler = None

    # ---- report content ------------------------------------------------------------------
    def build_report(self, user_id: int, today: date) -> str:
        rec = self.rec
        profile = rec.profiles.get(user_id)
        records = rec.exercises.list(user_id, today - timedelta(days=30), today)
        weight = ProfileRepository.number(profile, "weight_kg")
        summary = progress.day_summary(records, today, weight)
        lines = [f"🌙 <b>DAILY FITNESS REPORT — {format_date(today)}</b>", ""]

        # 1. today's activity
        lines.append("<b>1. Today's activity</b>")
        if summary["records"]:
            lines += [f"• {msg.one_line(r)}" for r in summary["records"]]
            lines.append(f"Calories: {msg.h(progress.calories_cell(summary['calories']))}")
        elif summary["status"] == "Rest day":
            lines.append("😴 Rest day logged.")
        else:
            lines.append("No exercise logged today.")

        # 2. comparison with previous performances (same exercise, same metric only)
        lines += ["", "<b>2. Compared with previous sessions</b>"]
        comparisons = self._comparisons(records, today)
        lines += [f"• {msg.h(c)}" for c in comparisons] or ["Not enough earlier data for the exercises done today."]

        # 3. progress observations
        lines += ["", "<b>3. Progress</b>"]
        week_start = today - timedelta(days=today.weekday())
        target = ProfileRepository.number(profile, "workout_days_per_week")
        cons = calc.weekly_consistency(records, week_start, int(target) if target else None, up_to=today)
        lines.append(f"Active days this week: {cons['active_days']}" +
                     (f" of your {cons['target_days']}-day target" if cons.get("target_days") else ""))
        today_prs = [p for p in calc.compute_personal_records(records).values() if p["date"] == today]
        if today_prs:
            lines += [f"🏆 {msg.h(msg.pr_text(dict(p, previous=None)))}" for p in today_prs]

        # 4. recovery
        wellness = rec.progress.recent_wellness(user_id, today, 3)
        recovery = progress.recovery_status(records, wellness, today)
        lines += ["", "<b>4. Recovery</b>"]
        if recovery["rest_recommended"]:
            lines.append("⚠️ Rest or light activity recommended: " + msg.h("; ".join(recovery["rest_reasons"])) + ".")
        else:
            lines.append(f"Consecutive training days: {recovery['consecutive_training_days']}. "
                         "No red flags in your logged data.")

        # 5. tomorrow
        lines += ["", "<b>5. Tomorrow</b>"]
        has_history = bool(calc.exercise_records(records))
        if not has_history:
            lines.append("I don't have enough workout history yet to tailor tomorrow's session. "
                         "Log today's activity or use /recommend for a conservative profile-based plan.")
        else:
            try:
                _, plan = rec.next_day(user_id, for_date=today + timedelta(days=1))
                if plan["type"] != "workout":
                    lines.append(f"🧘 Recovery day — {msg.h(plan.get('focus') or 'light activity')}.")
                else:
                    lines.append(f"🏋️ {msg.h(plan.get('focus') or 'Workout')} (~{plan.get('estimated_duration_minutes')} min):")
                lines += [f"• {msg.h(e['name'])} — {e['sets']} × {msg.h(e['reps'])}" for e in plan["exercises"]]
                lines.append("Full details with /recommend.")
            except GeminiError:
                lines.append("AI planner unavailable right now — try /recommend later.")

        # 6. motivation
        facts = {"exercises_today": len(summary["records"]), "active_days_this_week": cons["active_days"],
                 "new_records_today": len(today_prs), "rest_day": summary["status"] == "Rest day"}
        motivation = self.analyzer.motivation(facts) or "Consistency beats intensity — every logged day counts. 💪"
        lines += ["", "<b>6. Motivation</b>", msg.h(motivation), "", msg.DISCLAIMER]
        return "\n".join(lines)

    @staticmethod
    def _comparisons(records: list[dict], today: date) -> list[str]:
        out = []
        today_names = {r["name"] for r in calc.exercise_records(calc.on_day(records, today))}
        earlier = [r for r in calc.exercise_records(records) if r["date"] < today]
        for name in sorted(today_names):
            prog = calc.exercise_progression(records, name)
            cur = next((p for p in prog if p["date"] == today), None)
            prev = next((p for p in reversed(prog) if p["date"] < today), None)
            if not cur or not prev or not calc.for_exercise(earlier, name):
                continue
            for key, label in (("total_reps", "reps"), ("max_set", "best set"), ("max_weight", "kg"),
                               ("distance_km", "km"), ("pace", "pace")):
                if cur.get(key) is not None and prev.get(key) is not None:
                    fmt = format_pace if key == "pace" else (lambda v, lb=label: f"{format_number(v)} {lb}")
                    out.append(f"{name} {label if key == 'pace' else ''}: {fmt(cur[key])} today vs "
                               f"{fmt(prev[key])} on {prev['date'].strftime('%d %b')}".replace("  ", " ")
                               .replace(" :", ":"))
        return out[:8]

    # ---- delivery ----------------------------------------------------------------------------
    def run_due_reports(self, now: Optional[datetime] = None, force: bool = False) -> dict:
        now = now or datetime.now(self.config.tz)
        result = {"sent": [], "skipped": [], "failed": []}
        if not self.config.daily_report_enabled and not force:
            return result
        if not force and now.time() < self.config.daily_report_time:
            return result
        today = now.date()
        for user_id in sorted(self.config.authorized_user_ids):
            try:
                profile = self.rec.profiles.get(user_id)
                if profile.get("daily_report") == "off" and not force:
                    result["skipped"].append(user_id)
                    continue
                if self.state.get(user_id, REPORT_FLAG) == today.isoformat() and not force:
                    result["skipped"].append(user_id)
                    continue
                # mark first: never spam on partial failures/retries
                self.state.set(user_id, REPORT_FLAG, today.isoformat())
                self.telegram.send_message(user_id, self.build_report(user_id, today))
                result["sent"].append(user_id)
            except (TelegramError, GeminiError, Exception):  # noqa: BLE001
                logger.exception("Daily report failed for a user")
                result["failed"].append(user_id)
        return result

    def start_scheduler(self) -> None:
        if self._scheduler is not None:
            return
        from apscheduler.schedulers.background import BackgroundScheduler

        sched = BackgroundScheduler(timezone=self.config.timezone, daemon=True)
        t = self.config.daily_report_time
        sched.add_job(self.run_due_reports, "cron", hour=t.hour, minute=t.minute, id="daily_report",
                      misfire_grace_time=3 * 3600, coalesce=True, max_instances=1)
        # catch-up check: if the process was asleep at report time, send on the next wake
        sched.add_job(self.run_due_reports, "interval", minutes=30, id="daily_report_catchup",
                      max_instances=1, coalesce=True)
        sched.start()
        self._scheduler = sched
        logger.info("Daily report scheduler started for %s %s", t.strftime("%H:%M"), self.config.timezone)

    def shutdown(self) -> None:
        if self._scheduler is not None:
            self._scheduler.shutdown(wait=False)
            self._scheduler = None
