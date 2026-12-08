"""Telegram command implementations. Each returns a Reply (or None if it sent media itself)."""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Callable, Optional

from analytics import calculations as calc
from analytics import charts
from analytics import progress
from bot import keyboards
from bot import messages as msg
from database.profile_repository import PROFILE_FIELDS, ProfileRepository
from services.workout_service import Reply
from utils.date_utils import format_date, parse_iso_date
from utils.validators import ValidationError

logger = logging.getLogger(__name__)

PROFILE_EDIT = "profile_edit"
LOG_MODE = "log_mode"
FIELD_ALIASES = {
    "age": "age", "height": "height_cm", "weight": "weight_kg", "experience": "experience", "level": "experience",
    "goals": "goals", "goal": "goals", "days": "workout_days_per_week", "availability": "workout_days_per_week",
    "duration": "workout_duration_minutes", "time": "workout_duration_minutes", "equipment": "equipment",
    "environment": "environment", "preferences": "preferences", "limitations": "limitations",
    "injuries": "limitations", "injury": "limitations", "performance": "current_performance",
    "report": "daily_report", "dailyreport": "daily_report",
}


@dataclass
class Ctx:
    user_id: int
    chat_id: int
    args: str
    message_id: str


class Commands:
    def __init__(self, container):
        self.c = container
        self.registry: dict[str, Callable[[Ctx], Optional[Reply]]] = {
            "start": self.start, "help": self.help, "log": self.log, "today": self.today,
            "summary": self.summary, "recent": self.recent, "weekly": self.weekly, "monthly": self.monthly,
            "progress": self.progress, "recommend": self.recommend, "plan": self.plan, "records": self.records,
            "history": self.history, "rest": self.rest, "profile": self.profile, "editprofile": self.editprofile,
            "cancel": self.cancel, "chart": self.chart, "feeling": self.feeling, "undo": self.undo,
            "alternative": self.alternative, "alternatives": self.alternative, "report": self.report,
        }

    @property
    def today_date(self) -> date:
        return datetime.now(self.c.config.tz).date()

    # ---- basics ---------------------------------------------------------------------------
    def start(self, ctx: Ctx) -> Reply:
        profile = self.c.profiles.get(ctx.user_id)
        missing = ProfileRepository.missing_personal_fields(profile)
        text = msg.WELCOME
        if missing:
            text += "\n\n📝 Your profile is missing: " + ", ".join(PROFILE_FIELDS[f].label for f in missing) + "."
            return Reply(text, keyboards.profile_fields())
        return Reply(text)

    def help(self, ctx: Ctx) -> Reply:
        return Reply(msg.HELP)

    def log(self, ctx: Ctx) -> Reply:
        if ctx.args:
            return self.c.workout.handle_text(ctx.user_id, ctx.args, ctx.message_id, force_log=True)
        self.c.state.set(ctx.user_id, LOG_MODE, True)
        return Reply("📝 <b>What did you do?</b> Describe one or more exercises, e.g.\n"
                     "• <i>3 sets of 15 pushups and walked 2 km in 20 minutes</i>\n"
                     "• <i>Dumbbell curls 7.5 kg: 12, 10, 8</i>\n"
                     "• <i>Yesterday I ran 5 km in 31 minutes</i>\n\nSend /cancel to stop.")

    def cancel(self, ctx: Ctx) -> Reply:
        self.c.workout.clear_pending(ctx.user_id)
        self.c.state.clear_many(ctx.user_id, [PROFILE_EDIT, LOG_MODE])
        return Reply("✖️ Cancelled. Nothing pending.")

    # ---- data views ------------------------------------------------------------------------
    def today(self, ctx: Ctx) -> Reply:
        today = self.today_date
        records = self.c.exercises.list(ctx.user_id, today, today)
        weight = ProfileRepository.number(self.c.profiles.get(ctx.user_id), "weight_kg")
        return Reply(msg.today_message(progress.day_summary(records, today, weight)))

    def summary(self, ctx: Ctx) -> Reply:
        return Reply(self.c.recommendations.today_summary(ctx.user_id))

    def recent(self, ctx: Ctx) -> Reply:
        limit = 10
        if ctx.args.strip().isdigit():
            limit = max(1, min(int(ctx.args.strip()), 30))
        records = self.c.exercises.recent(ctx.user_id, limit)
        return Reply(msg.records_list(records, f"🕘 Your {len(records)} most recent records",
                                      "📭 No records yet. Send me your first workout!"))

    def history(self, ctx: Ctx) -> Reply:
        arg = ctx.args.strip()
        today = self.today_date
        if arg and (d := parse_iso_date(arg)):
            records = self.c.exercises.list(ctx.user_id, d, d)
            return Reply(msg.records_list(records, f"📜 History for {format_date(d)}", f"Nothing logged on {format_date(d)}."))
        days = 7
        if arg:
            if not arg.isdigit():
                return Reply("Usage: <code>/history</code>, <code>/history 30</code> or <code>/history 2026-12-01</code>")
            days = max(1, min(int(arg), 90))
        start = today - timedelta(days=days - 1)
        records = self.c.exercises.list(ctx.user_id, start, today)
        return Reply(msg.records_list(records, f"📜 History — last {days} day(s)",
                                      f"Nothing logged in the last {days} day(s)."))

    def records(self, ctx: Ctx) -> Reply:
        # Computed from the current (active) logs so corrections/deletions are always reflected.
        prs = calc.compute_personal_records(self.c.exercises.list(ctx.user_id))
        return Reply(msg.personal_records_message(prs))

    def chart(self, ctx: Ctx) -> Optional[Reply]:
        target = ctx.args.strip()
        if not target:
            return Reply("📈 Which chart would you like?", keyboards.chart_choices())
        return self.send_chart(ctx.user_id, ctx.chat_id, target)

    def send_chart(self, user_id: int, chat_id: int, target: str) -> Optional[Reply]:
        records = self.c.exercises.list(user_id)
        history = self.c.profiles.history(user_id, "weight_kg")
        try:
            png, caption = charts.build_chart(target, records, self.today_date, history)
        except charts.ChartUnavailable as exc:
            return Reply(f"📉 {msg.h(str(exc))}")
        self.c.telegram.send_photo(chat_id, png, msg.h(caption))
        return None

    # ---- analysis & coaching -----------------------------------------------------------------
    def weekly(self, ctx: Ctx) -> Reply:
        return Reply(self.c.recommendations.weekly(ctx.user_id))

    def monthly(self, ctx: Ctx) -> Reply:
        return Reply(self.c.recommendations.monthly(ctx.user_id))

    def progress(self, ctx: Ctx) -> Reply:
        return Reply(self.c.recommendations.long_term(ctx.user_id))

    def recommend(self, ctx: Ctx) -> Reply:
        text, _ = self.c.recommendations.next_day(ctx.user_id, ctx.args)
        return Reply(text, keyboards.after_recommendation())

    def plan(self, ctx: Ctx) -> Reply:
        return Reply(self.c.recommendations.seven_day(ctx.user_id, ctx.args))

    def alternative(self, ctx: Ctx) -> Reply:
        if not ctx.args.strip():
            return Reply("Usage: <code>/alternative pull-ups</code> or <code>/alternative squats knee hurts</code>")
        parts = ctx.args.strip().split(maxsplit=1)
        # allow multi-word exercise names before a reason separated by ' - ' or ' because '
        m = re.split(r"\s+(?:-|because|as|since)\s+", ctx.args.strip(), maxsplit=1)
        exercise, reason = (m[0], m[1]) if len(m) == 2 else (ctx.args.strip(), "")
        if len(exercise) > 40 and len(parts) == 2:
            exercise, reason = parts[0], parts[1]
        return Reply(self.c.recommendations.alternatives(ctx.user_id, exercise, reason))

    def report(self, ctx: Ctx) -> Reply:
        return Reply(self.c.notifications.build_report(ctx.user_id, self.today_date))

    # ---- logging helpers ------------------------------------------------------------------------
    def rest(self, ctx: Ctx) -> Reply:
        return self.c.workout.log_rest_day(ctx.user_id, msg.h(ctx.args)[:200], ctx.message_id)

    def feeling(self, ctx: Ctx) -> Reply:
        if not ctx.args.strip():
            return Reply("How do you feel? e.g. <code>/feeling legs sore, tired 4/5</code> or "
                         "<code>/feeling left shoulder pain</code>")
        return self.c.workout.record_feeling(ctx.user_id, ctx.args)

    def undo(self, ctx: Ctx) -> Reply:
        return self.c.workout.undo(ctx.user_id)

    # ---- profile ----------------------------------------------------------------------------------
    def profile(self, ctx: Ctx) -> Reply:
        return Reply(msg.profile_message(self.c.profiles.get(ctx.user_id)), keyboards.profile_fields())

    def editprofile(self, ctx: Ctx) -> Reply:
        args = ctx.args.strip()
        if not args:
            return Reply("✏️ Which field do you want to update?", keyboards.profile_fields())
        key_word, _, value = args.partition(" ")
        field = FIELD_ALIASES.get(key_word.lower()) or (key_word.lower() if key_word.lower() in PROFILE_FIELDS else None)
        if not field:
            return Reply("Unknown field. Fields: " + ", ".join(sorted(set(FIELD_ALIASES))) +
                         "\nExample: <code>/editprofile weight 68</code>")
        if not value.strip():
            return self.ask_profile_value(ctx.user_id, field)
        return self.save_profile_value(ctx.user_id, field, value)

    def ask_profile_value(self, user_id: int, field: str) -> Reply:
        self.c.state.set(user_id, PROFILE_EDIT, {"field": field})
        spec = PROFILE_FIELDS[field]
        kb = keyboards.experience_choices() if field == "experience" else (
            keyboards.report_choices() if field == "daily_report" else None)
        return Reply(f"✏️ <b>{spec.label}</b>\n{msg.h(spec.prompt)}\n\n<i>Send /cancel to stop.</i>", kb)

    def save_profile_value(self, user_id: int, field: str, value: str) -> Reply:
        try:
            saved = self.c.profiles.set_field(user_id, field, value)
        except ValidationError as exc:
            self.c.state.set(user_id, PROFILE_EDIT, {"field": field})
            return Reply(f"⚠️ {msg.h(str(exc))} Please try again, or /cancel.")
        self.c.state.clear(user_id, PROFILE_EDIT)
        if field == "weight_kg":
            try:
                self.c.workout.refresh_daily_summary(user_id, self.today_date)
            except Exception:  # noqa: BLE001
                logger.exception("summary refresh after weight update failed")
        return Reply(f"✅ {PROFILE_FIELDS[field].label} updated to <b>{msg.h(saved)}</b>.\n"
                     "Update another field?", keyboards.profile_fields())
