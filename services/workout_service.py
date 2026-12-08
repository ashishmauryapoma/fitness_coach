"""Exercise logging workflow: parse → validate → dedupe → save → PRs → summary.

Pending clarifications/confirmations are kept in the persistent Bot_State sheet.
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Optional

from ai.exercise_parser import ExerciseParser, ParseResult
from analytics import calculations as calc
from analytics import progress
from bot import keyboards
from bot import messages as msg
from database.exercise_repository import STATUS_DELETED, STATUS_SUPERSEDED, ExerciseRepository
from database.profile_repository import ProfileRepository
from database.progress_repository import ProgressRepository
from database.state_repository import StateRepository
from utils.date_utils import format_date
from utils.validators import ExerciseEntry, normalize_exercise

logger = logging.getLogger(__name__)

PENDING_CLARIFY = "pending_clarification"
PENDING_DUPLICATE = "pending_duplicate"
PENDING_CORRECTION = "pending_correction"
PENDING_REST = "pending_rest"
LAST_BATCH = "last_batch"
PENDING_TTL = timedelta(minutes=30)


@dataclass
class Reply:
    text: str
    keyboard: Optional[dict] = None
    extra: list["Reply"] = field(default_factory=list)


class WorkoutService:
    def __init__(self, parser: ExerciseParser, exercises: ExerciseRepository, progress_repo: ProgressRepository,
                 profiles: ProfileRepository, state: StateRepository, tz, duplicate_window_minutes: int = 30,
                 max_log_age_days: int = 365, analyzer=None):
        self.parser = parser
        self.exercises = exercises
        self.progress = progress_repo
        self.profiles = profiles
        self.state = state
        self.tz = tz
        self.duplicate_window = duplicate_window_minutes
        self.max_log_age_days = max_log_age_days
        self.analyzer = analyzer

    def now(self) -> datetime:
        return datetime.now(self.tz)

    # ---- entry point for free text -------------------------------------------------
    def handle_text(self, user_id: int, text: str, message_id: str, sent_at: Optional[datetime] = None,
                    force_log: bool = False) -> Reply:
        now = self.now()
        pending = self.state.get(user_id, PENDING_CLARIFY, max_age=PENDING_TTL)
        to_parse = text
        if pending:
            to_parse = (f"{pending['text']}\n[The bot asked: \"{pending['question']}\" — "
                        f"the user answered: \"{text}\"]")
            self.state.clear(user_id, PENDING_CLARIFY)
            force_log = True

        if self.exercises.message_already_logged(user_id, message_id):
            return Reply("ℹ️ That message was already recorded.")

        recent_names = list(dict.fromkeys(r["name"] for r in self.exercises.recent(user_id, 10)
                                          if not calc.is_rest(r)))
        result = self.parser.parse(to_parse, now, recent_names, force_log=force_log)
        replies: list[Reply] = []

        if result.wellness:
            replies.append(self._save_wellness(user_id, result.wellness, now.date()))

        if result.intent == "correction" and not result.questions:
            replies.insert(0, self._prepare_correction(user_id, result, now.date()))
        elif result.needs_clarification:
            self.state.set(user_id, PENDING_CLARIFY, {"text": to_parse[:1500], "question": result.questions[0]})
            question = "\n".join(f"❓ {msg.h(q)}" for q in result.questions)
            replies.insert(0, Reply(question + "\n\n<i>Reply with the details, or /cancel.</i>"))
        elif result.entries:
            replies.insert(0, self._save_or_confirm(user_id, result.entries, message_id, sent_at or now))
        elif result.intent == "question":
            replies.insert(0, self._answer_question(user_id, text))
        elif not result.wellness:
            replies.insert(0, Reply("🤔 I didn't find any exercise in that message.\n"
                                    "Try something like <i>\"did 3 sets of 12 squats\"</i> or "
                                    "<i>\"walked 2 km in 25 minutes\"</i>. See /help for commands."))
        first, *rest = replies
        first.extra.extend(rest)
        return first

    # ---- saving ------------------------------------------------------------------------
    def _save_or_confirm(self, user_id: int, entries: list[ExerciseEntry], message_id: str, sent_at: datetime) -> Reply:
        dupes = self.exercises.find_recent_duplicates(user_id, entries, self.duplicate_window, self.now())
        if dupes:
            self.state.set(user_id, PENDING_DUPLICATE, {
                "entries": [e.to_dict() for e in entries], "message_id": message_id,
                "sent_at": sent_at.isoformat()})
            names = ", ".join(sorted({d[0].name for d in dupes}))
            return Reply(f"⚠️ This looks identical to something you logged a few minutes ago ({msg.h(names)}).\n"
                         "Do you want to save it again?", keyboards.confirm_duplicate())
        return self.save_entries(user_id, entries, message_id, sent_at)

    def save_entries(self, user_id: int, entries: list[ExerciseEntry], message_id: str, sent_at: datetime,
                     source: str = "telegram", corrects: str = "") -> Reply:
        batch_id = uuid.uuid4().hex[:10]
        saved = self.exercises.add_entries(user_id, entries, source=source, message_id=message_id,
                                           batch_id=batch_id, timestamp=sent_at, corrects=corrects)
        self.state.set(user_id, LAST_BATCH, {"batch_id": batch_id, "at": self.now().isoformat()})
        new_prs = self._update_personal_records(user_id)
        for d in sorted({e.date for e in entries}):
            self.refresh_daily_summary(user_id, d)
        assumptions = sorted({a for e in entries for a in e.assumptions})
        note = ("Note: " + "; ".join(assumptions)) if assumptions else ""
        return Reply(msg.saved_message(saved, new_prs, self.now().date(), note), keyboards.undo(batch_id))

    def confirm_duplicate(self, user_id: int, save: bool) -> Reply:
        pending = self.state.get(user_id, PENDING_DUPLICATE, max_age=PENDING_TTL)
        self.state.clear(user_id, PENDING_DUPLICATE)
        if not pending:
            return Reply("This confirmation has expired. Please send the workout again if needed.")
        if not save:
            return Reply("👍 Not saved.")
        entries = [ExerciseEntry.from_dict(e) for e in pending["entries"]]
        return self.save_entries(user_id, entries, pending["message_id"],
                                 datetime.fromisoformat(pending["sent_at"]))

    def undo(self, user_id: int, batch_id: Optional[str] = None) -> Reply:
        if batch_id is None:
            last = self.state.get(user_id, LAST_BATCH)
            batch_id = last.get("batch_id") if last else None
        records = self.exercises.by_batch(user_id, batch_id) if batch_id else []
        if not records:
            return Reply("Nothing to undo (it may have been undone already).")
        for r in records:
            self.exercises.set_status(user_id, r["log_id"], STATUS_DELETED)
            # restore a record this one had replaced
            if r.get("corrects"):
                self.exercises.set_status(user_id, r["corrects"], "active")
        self._rebuild_after_change(user_id, {r["date"] for r in records})
        names = ", ".join(r["name"] for r in records)
        return Reply(f"↩️ Undone: {msg.h(names)}. (Kept in history, marked as deleted.)")

    # ---- rest days ----------------------------------------------------------------------
    def log_rest_day(self, user_id: int, note: str, message_id: str, force: bool = False) -> Reply:
        today = self.now().date()
        day = self.exercises.list(user_id, today, today)
        if any(calc.is_rest(r) for r in day):
            return Reply("😴 Today is already logged as a rest day.")
        if not force and calc.exercise_records(day):
            self.state.set(user_id, PENDING_REST, {"note": note, "message_id": message_id})
            return Reply("You've already logged exercise today. Log a rest day anyway?",
                         keyboards.confirm_rest_with_exercises())
        self.exercises.add_rest_day(user_id, today, note, message_id)
        self.refresh_daily_summary(user_id, today)
        return Reply("😴 <b>Rest day recorded.</b> Recovery is when you get stronger — hydrate, sleep well "
                     "and keep moving gently.")

    def confirm_rest(self, user_id: int, yes: bool) -> Reply:
        pending = self.state.get(user_id, PENDING_REST, max_age=PENDING_TTL)
        self.state.clear(user_id, PENDING_REST)
        if not pending or not yes:
            return Reply("👍 Rest day not logged.")
        return self.log_rest_day(user_id, pending.get("note", ""), pending.get("message_id", ""), force=True)

    # ---- wellness -------------------------------------------------------------------------
    def _save_wellness(self, user_id: int, w: dict, today: date) -> Reply:
        self.progress.add_wellness(user_id, today, w.get("fatigue"), w.get("sore_groups", []),
                                   bool(w.get("pain")), w.get("notes", ""))
        parts = ["📝 Noted how you're feeling."]
        if w.get("fatigue"):
            parts.append(f"Fatigue: {w['fatigue']}/5")
        if w.get("sore_groups"):
            parts.append("Sore: " + msg.h(", ".join(w["sore_groups"])))
        text = " ".join(parts[:1]) + ("\n" + "\n".join(parts[1:]) if len(parts) > 1 else "")
        if w.get("pain"):
            text += ("\n\n⚠️ Since you mentioned pain or an injury, I'll keep recommendations to rest and gentle "
                     "movement. Please don't train through pain, and see a doctor or physiotherapist if it persists.")
        else:
            text += "\nI'll take this into account in your next recommendations."
        return Reply(text)

    def record_feeling(self, user_id: int, text: str) -> Reply:
        now = self.now()
        result = self.parser.parse(f"How I feel: {text}", now, [])
        if not result.wellness:
            return Reply("Tell me how you feel, e.g. <code>/feeling legs sore, quite tired</code>.")
        return self._save_wellness(user_id, result.wellness, now.date())

    # ---- corrections ---------------------------------------------------------------------
    def _prepare_correction(self, user_id: int, result: ParseResult, today: date) -> Reply:
        corr = result.correction or {}
        target_date = None
        if corr.get("target_date"):
            try:
                target_date = date.fromisoformat(str(corr["target_date"])[:10])
            except ValueError:
                target_date = None
        target = self.exercises.find_correction_target(user_id, corr.get("target_exercise"), target_date)
        if not target:
            what = msg.h(corr.get("target_exercise") or "a recent exercise")
            return Reply(f"I couldn't find {what} to change. Use /recent to see your latest records.")
        if corr.get("action") == "delete":
            self.state.set(user_id, PENDING_CORRECTION, {"log_id": target["log_id"], "new": None})
            return Reply(msg.correction_preview(target, None), keyboards.confirm_correction())

        new_values = corr.get("new_values") or {}
        raw = {
            "name": new_values.get("name") or target["name"],
            "category": target["category"],
            "sets": target["sets"], "reps_per_set": target["reps_per_set"],
            "reps": None if target["reps_per_set"] else target["total_reps"],
            "weight": target["weight_kg"], "weight_unit": "kg",
            "distance": target["distance_km"], "distance_unit": "km",
            "duration": target["duration_minutes"], "duration_unit": "min",
            "date": target["date"].isoformat(), "notes": target["notes"],
        }
        reps_changed = any(new_values.get(k) is not None for k in ("reps", "reps_per_set"))
        if reps_changed:
            raw["reps_per_set"] = new_values.get("reps_per_set")
            raw["reps"] = new_values.get("reps")
        if new_values.get("sets") is not None:
            raw["sets"] = new_values["sets"]
            if not reps_changed and target["reps_per_set"] and len(set(target["reps_per_set"])) == 1:
                raw["reps_per_set"], raw["reps"] = None, target["reps_per_set"][0]
        for key in ("weight", "distance", "duration"):
            if new_values.get(key) is not None:
                raw[key] = new_values[key]
                raw[f"{key}_unit"] = new_values.get(f"{key}_unit")
        if new_values.get("date"):
            raw["date"] = new_values["date"]

        normalized = normalize_exercise(raw, target["date"], today, self.max_log_age_days)
        if not normalized.entry:
            return Reply("❓ " + msg.h(normalized.questions[0]))
        preview = dict(normalized.entry.to_dict(), date=normalized.entry.date)
        self.state.set(user_id, PENDING_CORRECTION, {"log_id": target["log_id"], "new": normalized.entry.to_dict()})
        return Reply(msg.correction_preview(target, preview), keyboards.confirm_correction())

    def confirm_correction(self, user_id: int, apply: bool) -> Reply:
        pending = self.state.get(user_id, PENDING_CORRECTION, max_age=PENDING_TTL)
        self.state.clear(user_id, PENDING_CORRECTION)
        if not pending or not apply:
            return Reply("👍 No changes made.")
        old = self.exercises.get(user_id, pending["log_id"])
        if not old or old["status"] != "active":
            return Reply("That record has already been changed. Use /recent to check.")
        if pending["new"] is None:
            self.exercises.set_status(user_id, old["log_id"], STATUS_DELETED)
            self._rebuild_after_change(user_id, {old["date"]})
            return Reply(f"🗑 Deleted {msg.h(old['name'])} ({format_date(old['date'])}). It stays in history, marked as deleted.")
        entry = ExerciseEntry.from_dict(pending["new"])
        # Write the new row first, then retire the old one, so a failure never loses data.
        reply = self.save_entries(user_id, [entry], message_id="", sent_at=self.now(),
                                  source="telegram:correction", corrects=old["log_id"])
        self.exercises.set_status(user_id, old["log_id"], STATUS_SUPERSEDED)
        self._rebuild_after_change(user_id, {old["date"], entry.date})
        reply.text = "✏️ <b>Correction saved.</b>\n\n" + reply.text
        return reply

    # ---- derived data -------------------------------------------------------------------------
    def _rebuild_after_change(self, user_id: int, dates: set[date]) -> None:
        for d in dates:
            self.refresh_daily_summary(user_id, d)

    def refresh_daily_summary(self, user_id: int, d: date) -> dict:
        records = self.exercises.list(user_id, d, d)
        weight = ProfileRepository.number(self.profiles.get(user_id), "weight_kg")
        summary = progress.day_summary(records, d, weight)
        try:
            self.progress.upsert_daily_summary(user_id, progress.daily_summary_row(summary))
        except Exception:  # noqa: BLE001 - the log itself is already saved
            logger.exception("Failed to update Daily_Summary for %s", d)
        return summary

    def _update_personal_records(self, user_id: int) -> list[dict]:
        try:
            computed = calc.compute_personal_records(self.exercises.list(user_id))
            stored = self.progress.personal_records(user_id)
            new = calc.new_personal_records(stored, computed)
            self.progress.add_personal_records(user_id, new)
            # Only celebrate records that beat a previous value; first-ever values are baselines.
            return [p for p in new if p.get("previous") is not None]
        except Exception:  # noqa: BLE001
            logger.exception("Personal record update failed")
            return []

    def _answer_question(self, user_id: int, question: str) -> Reply:
        if not self.analyzer:
            return Reply("I'm best at logging and planning workouts — see /help.")
        today = self.now().date()
        recs = self.exercises.list(user_id, today - timedelta(days=13), today)
        context = {"last_14_days": progress.history_digest(recs, today - timedelta(days=13), today)}
        answer = self.analyzer.answer_question(question, self.profiles.get(user_id), context)
        if not answer:
            return Reply(msg.AI_UNAVAILABLE)
        return Reply("💬 " + msg.h(answer) + "\n\n" + msg.DISCLAIMER)

    def clear_pending(self, user_id: int) -> None:
        self.state.clear_many(user_id, [PENDING_CLARIFY, PENDING_DUPLICATE, PENDING_CORRECTION, PENDING_REST])
