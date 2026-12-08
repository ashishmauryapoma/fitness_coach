"""Message templates and formatters (Telegram HTML parse mode).

All user- and AI-provided text is escaped with h() before it is embedded.
"""
from __future__ import annotations

import html
from collections import defaultdict
from datetime import date
from typing import Iterable, Optional

from analytics import calculations as calc
from analytics.progress import calories_cell, format_change
from database.profile_repository import PROFILE_FIELDS
from utils.date_utils import format_date, format_duration, format_number, format_pace

DISCLAIMER = ("<i>ℹ️ AI-generated guidance, not medical advice. Stop if anything hurts and consult a "
              "qualified professional for pain or injury.</i>")
GENERIC_ERROR = "⚠️ Something went wrong on my side. Your existing data is safe — please try again in a minute."
AI_UNAVAILABLE = ("⚠️ The AI service is temporarily unavailable, so I couldn't process that. "
                  "Nothing was saved — please send it again in a minute.")
STORAGE_UNAVAILABLE = "⚠️ I couldn't reach Google Sheets right now. Nothing was changed — please try again shortly."
RATE_LIMITED = "⏳ You're sending messages very quickly. Please wait a few seconds and try again."
UNAUTHORIZED = ("🔒 This is a private fitness bot. Your Telegram user ID is <code>{user_id}</code>. "
                "Ask the owner to add it to AUTHORIZED_USER_IDS if you should have access.")


def h(text) -> str:
    return html.escape(str(text), quote=False) if text is not None else ""


WELCOME = """👋 <b>Welcome to your AI Fitness Coach!</b>

Just tell me what you did, in plain words:
• <i>Walked 3 km in 35 minutes</i>
• <i>Did 3 sets of 15 pushups</i>
• <i>Dumbbell curls with 5 kg, 3 sets of 12</i>
• <i>Held a plank for 60 seconds</i>

I'll save it to Google Sheets, track your progress and records, and suggest your next workouts.

Start by setting up your profile with /editprofile (age, height, weight, experience…) so recommendations fit you. See /help for everything I can do."""

HELP = """<b>🏋️ AI Fitness Coach — commands</b>

<b>Logging</b>
/log — log a workout (or just send a message anytime)
/rest — record a rest day
/feeling — report fatigue, soreness or pain
/undo — undo your last logged message
/cancel — cancel the current operation

<b>Your data</b>
/today — today's exercise records
/summary — today's fitness summary
/recent — most recent records
/history [days | YYYY-MM-DD] — past logs (default 7 days)
/records — personal bests
/chart &lt;exercise|weight|consistency&gt; — progress chart

<b>Analysis</b>
/weekly — weekly performance analysis
/monthly — monthly performance analysis
/progress — long-term progress

<b>Coaching</b>
/recommend [note] — tomorrow's workout
/plan [note] — complete 7-day plan
/alternative &lt;exercise&gt; [reason] — swap an exercise
/report — send today's evening report now

<b>Profile</b>
/profile — view your fitness profile
/editprofile — update it (or: /editprofile weight 68)

💡 Fix mistakes naturally: <i>"actually it was 4 sets"</i> or <i>"delete the last run"</i>."""

COMMAND_DESCRIPTIONS = [
    ("start", "Start the bot"), ("help", "Show all commands"), ("log", "Log a workout"),
    ("today", "Today's exercise records"), ("summary", "Today's fitness summary"),
    ("recent", "Most recent records"), ("weekly", "Weekly performance analysis"),
    ("monthly", "Monthly performance analysis"), ("progress", "Long-term progress"),
    ("recommend", "Next-day workout recommendation"), ("plan", "Seven-day workout plan"),
    ("records", "Personal records"), ("history", "Historical exercise logs"),
    ("rest", "Record a rest day"), ("feeling", "Report fatigue / soreness"),
    ("chart", "Progress chart, e.g. /chart pushups"), ("alternative", "Exercise alternatives"),
    ("profile", "Show fitness profile"), ("editprofile", "Edit fitness profile"),
    ("undo", "Undo last logged message"), ("report", "Daily report now"), ("cancel", "Cancel current operation"),
]


# ---- exercise formatting ---------------------------------------------------------
def entry_detail_lines(r: dict) -> list[str]:
    """Lines describing one record (dict with name, sets, reps_per_set, ...)."""
    lines = []
    reps = r.get("reps_per_set")
    if reps:
        if len(set(reps)) == 1:
            lines.append(f"Sets: {len(reps)} × {reps[0]} reps")
        else:
            lines.append(f"Sets: {len(reps)} ({', '.join(map(str, reps))} reps)")
        if len(reps) > 1:
            lines.append(f"Total reps: {r.get('total_reps')}")
    elif r.get("total_reps"):
        lines.append(f"Repetitions: {r['total_reps']}")
    if r.get("weight_kg") is not None:
        lines.append(f"Weight: {format_number(r['weight_kg'])} kg")
    if r.get("distance_km") is not None:
        lines.append(f"Distance: {format_number(r['distance_km'], 3)} km")
    if r.get("duration_minutes") is not None:
        label = "Hold" if calc.kind_for_record(r) == "timed" else "Duration"
        per = " per set" if label == "Hold" and (r.get("sets") or 1) > 1 else ""
        lines.append(f"{label}: {format_duration(r['duration_minutes'])}{per}")
    pace = calc.pace_min_per_km(r.get("distance_km"), r.get("duration_minutes"))
    if pace and r.get("name") in {"Running", "Walking"}:
        lines.append(f"Average pace: {format_pace(pace)}")
    elif pace and r.get("name") == "Cycling":
        lines.append(f"Average speed: {calc.speed_kmh(r['distance_km'], r['duration_minutes'])} km/h")
    return lines


def one_line(r: dict) -> str:
    if calc.is_rest(r):
        return "😴 Rest day" + (f" — {h(r['notes'])}" if r.get("notes") else "")
    parts = [f"<b>{h(r['name'])}</b>"]
    reps = r.get("reps_per_set")
    if reps:
        parts.append(f"{len(reps)}×{reps[0]}" if len(set(reps)) == 1 else f"{len(reps)} sets ({'/'.join(map(str, reps))})")
    elif r.get("total_reps"):
        parts.append(f"{r['total_reps']} reps")
    if r.get("weight_kg") is not None:
        parts.append(f"@ {format_number(r['weight_kg'])} kg")
    if r.get("distance_km") is not None:
        parts.append(f"{format_number(r['distance_km'], 3)} km")
    if r.get("duration_minutes") is not None:
        parts.append(format_duration(r["duration_minutes"]) + (" hold" if calc.kind_for_record(r) == "timed" else ""))
    return " · ".join(parts)


def saved_message(records: list[dict], new_prs: list[dict], today: date, note: str = "") -> str:
    blocks = []
    for r in records:
        title = f"✅ <b>{h(r['name'])} recorded!</b>"
        if r.get("date") and r["date"] != today:
            title += f" <i>({format_date(r['date'])})</i>"
        blocks.append("\n".join([title] + [h(x) for x in entry_detail_lines(r)]))
    text = "\n\n".join(blocks)
    if new_prs:
        text += "\n\n" + "\n".join(f"🏆 <b>New personal record!</b> {h(pr_text(p))}" for p in new_prs)
    if note:
        text += f"\n\n<i>{h(note)}</i>"
    return text + "\n\n<i>Saved to Google Sheets.</i>"


def pr_text(p: dict) -> str:
    label, unit = calc.PR_LABELS[p["type"]]
    value = format_pace(p["value"]) if p["type"] == "best_pace" else f"{format_number(p['value'])} {unit}"
    prev = ""
    if p.get("previous") is not None:
        prev_v = format_pace(p["previous"]) if p["type"] == "best_pace" else format_number(p["previous"])
        prev = f" (previous: {prev_v})"
    return f"{p['exercise']} — {label.lower()}: {value}{prev}"


def records_list(records: Iterable[dict], title: str, empty: str) -> str:
    records = list(records)
    if not records:
        return empty
    by_day: dict[date, list[dict]] = defaultdict(list)
    for r in records:
        by_day[r["date"]].append(r)
    out = [f"<b>{h(title)}</b>"]
    for d in sorted(by_day, reverse=True):
        out.append(f"\n📅 <b>{format_date(d)}</b>")
        out.extend(f"• {one_line(r)}" for r in by_day[d])
    return "\n".join(out)


def today_message(summary: dict) -> str:
    recs = summary["records"]
    if not recs:
        if summary["status"] == "Rest day":
            return "😴 Today is logged as a <b>rest day</b>. Recovery is part of training!"
        return "📭 Nothing logged today yet. Just send me what you did, e.g. <i>walked 3 km in 30 minutes</i>."
    lines = ["📊 <b>YOUR DAILY FITNESS SUMMARY</b>", f"<i>{format_date(summary['date'])}</i>", ""]
    lines.extend(f"• {one_line(r)}" for r in recs)
    lines.append("")
    lines.append(f"Total exercises: {summary['total_exercises']}")
    return "\n".join(lines) + "\n\n<i>Your activity has been saved to Google Sheets.</i>"


def summary_message(summary: dict, ai_text: Optional[str]) -> str:
    if not summary["records"]:
        return today_message(summary)
    lines = ["📊 <b>TODAY'S FITNESS SUMMARY</b>", f"<i>{format_date(summary['date'])}</i>", ""]
    for name, reps in summary["reps_by_exercise"].items():
        lines.append(f"• {h(name)}: {reps} reps")
    for name, km in summary["distances"].items():
        lines.append(f"• {h(name)}: {format_number(km, 3)} km")
    other = [r for r in summary["records"] if not r.get("total_reps") and not r.get("distance_km")]
    for r in other:
        lines.append(f"• {one_line(r)}")
    lines += ["", f"Exercises logged: {summary['total_exercises']}",
              f"Logged exercise time: {format_duration(summary['total_duration']) if summary['total_duration'] else 'not recorded'}",
              f"Muscle groups: {h(', '.join(summary['muscle_groups']) or '—')}",
              f"Calories: {h(calories_cell(summary['calories']))}"]
    if ai_text:
        lines += ["", "🧠 <b>Coach's take</b>", h(ai_text)]
    return "\n".join(lines)


def personal_records_message(prs: dict) -> str:
    if not prs:
        return "🏆 No personal records yet — they'll appear automatically as you log workouts."
    lines = ["🏆 <b>PERSONAL RECORDS</b>"]
    by_ex: dict[str, list[dict]] = defaultdict(list)
    for p in prs.values():
        by_ex[p["exercise"]].append(p)
    for ex in sorted(by_ex):
        lines.append(f"\n<b>{h(ex)}</b>")
        for p in sorted(by_ex[ex], key=lambda x: x["type"]):
            label, unit = calc.PR_LABELS.get(p["type"], (p["type"], p.get("unit", "")))
            value = format_pace(p["value"]) if p["type"] == "best_pace" else f"{format_number(p['value'])} {unit}"
            when = f" — {format_date(p['date'])}" if p.get("date") else ""
            lines.append(f"• {label}: {value}{when}")
    return "\n".join(lines)


def profile_message(profile: dict) -> str:
    lines = ["👤 <b>YOUR FITNESS PROFILE</b>", ""]
    units = {"height_cm": " cm", "weight_kg": " kg", "workout_duration_minutes": " min", "age": " years"}
    for key, f in PROFILE_FIELDS.items():
        value = profile.get(key)
        shown = f"{h(value)}{units.get(key, '')}" if value else "<i>not set</i>"
        lines.append(f"<b>{f.label}:</b> {shown}")
    lines.append("\nUpdate with /editprofile, e.g. <code>/editprofile weight 68</code>")
    return "\n".join(lines)


# ---- plans ----------------------------------------------------------------------------
def exercise_plan_lines(ex: dict, index: int) -> list[str]:
    weight = ""
    if ex.get("weight_kg") is not None:
        weight = f" @ {format_number(ex['weight_kg'])} kg"
    head = f"{index}. <b>{h(ex['name'])}</b> ({h(ex['muscle_group'])}) — {ex['sets']} × {h(ex['reps'])}{weight}"
    lines = [head]
    if ex.get("rest_seconds"):
        lines.append(f"   Rest: {ex['rest_seconds']} s")
    if ex.get("weight_note"):
        lines.append(f"   💡 {h(ex['weight_note'])}")
    if ex.get("explanation"):
        lines.append(f"   <i>{h(ex['explanation'])}</i>")
    return lines


def day_plan_body(day: dict) -> list[str]:
    lines = []
    if day["type"] == "rest":
        return ["😴 Full rest day. Sleep well, eat well, stay lightly active."]
    if day.get("warmup"):
        lines.append("🔥 <b>Warm-up:</b> " + h("; ".join(day["warmup"])))
    for i, ex in enumerate(day.get("exercises", []), 1):
        lines.extend(exercise_plan_lines(ex, i))
    if day.get("cooldown"):
        lines.append("🧊 <b>Cool-down:</b> " + h("; ".join(day["cooldown"])))
    if day.get("estimated_duration_minutes"):
        lines.append(f"⏱ Estimated duration: ~{day['estimated_duration_minutes']} min")
    return lines


def next_day_message(plan: dict, limitations: list[str]) -> str:
    d = date.fromisoformat(plan["date"])
    kind = "🧘 RECOVERY DAY" if plan["type"] != "workout" else "🏋️ WORKOUT"
    lines = [f"<b>{kind} — {format_date(d)}</b>"]
    if plan.get("focus"):
        lines.append(f"Focus: {h(plan['focus'])}")
    lines.append("")
    lines += day_plan_body(plan)
    if plan.get("reasoning"):
        lines += ["", "🧠 <b>Why this workout</b>", h(plan["reasoning"])]
    if plan.get("notes"):
        lines += ["", h(plan["notes"])]
    if plan.get("safety_adjustments"):
        lines += ["", "🛡 <b>Safety adjustments</b>"] + [f"• {h(n)}" for n in plan["safety_adjustments"]]
    if limitations:
        lines += ["", "📌 <b>Data limitations</b>"] + [f"• {h(x)}" for x in limitations]
    return "\n".join(lines) + "\n\n" + DISCLAIMER


def week_plan_message(plan: dict, limitations: list[str]) -> str:
    lines = ["📅 <b>YOUR 7-DAY WORKOUT PLAN</b>"]
    if plan.get("weekly_notes"):
        lines += [h(plan["weekly_notes"])]
    icons = {"workout": "🏋️", "recovery": "🧘", "rest": "😴"}
    for day in plan["days"]:
        d = date.fromisoformat(day["date"])
        lines += ["", f"{icons.get(day['type'], '•')} <b>Day {day['day_number']} — {format_date(d)}</b>"
                      + (f": {h(day.get('focus'))}" if day.get("focus") else "")]
        if day.get("explanation"):
            lines.append(f"<i>{h(day['explanation'])}</i>")
        lines += day_plan_body(day)
    if plan.get("safety_adjustments"):
        lines += ["", "🛡 <b>Safety adjustments</b>"] + [f"• {h(n)}" for n in plan["safety_adjustments"][:10]]
    if limitations:
        lines += ["", "📌 <b>Data limitations</b>"] + [f"• {h(x)}" for x in limitations]
    lines += ["", "Need a swap? Use /alternative &lt;exercise&gt;."]
    return "\n".join(lines) + "\n\n" + DISCLAIMER


def alternatives_message(exercise: str, alts: list[dict]) -> str:
    if not alts:
        return f"I couldn't come up with safe alternatives to {h(exercise)} right now. Please try again."
    lines = [f"🔄 <b>Alternatives to {h(exercise)}</b>", ""]
    for i, a in enumerate(alts, 1):
        lines += exercise_plan_lines(a, i)
        if a.get("equipment"):
            lines.append(f"   Equipment: {h(a['equipment'])}")
    return "\n".join(lines) + "\n\n" + DISCLAIMER


# ---- analysis ------------------------------------------------------------------------
def period_block(stats: dict) -> list[str]:
    lines = [f"Active days: {stats['active_days']}",
             f"Exercises logged: {stats['total_exercises']}"]
    if stats["total_reps"]:
        lines.append(f"Total repetitions (all exercises): {stats['total_reps']}")
    if stats["total_distance_km"]:
        lines.append(f"Total distance (all cardio): {format_number(stats['total_distance_km'], 2)} km")
    if stats["total_duration_min"]:
        lines.append(f"Logged exercise time: {format_duration(stats['total_duration_min'])}")
    if stats["per_exercise"]:
        lines.append("")
        for name, s in stats["per_exercise"].items():
            bits = [f"{s['sessions']} day(s)"]
            if s.get("total_reps"):
                bits.append(f"{s['total_reps']} reps")
            if s.get("max_set"):
                bits.append(f"best set {s['max_set']}")
            if s.get("max_weight_kg"):
                bits.append(f"max {format_number(s['max_weight_kg'])} kg")
            if s.get("distance_km"):
                bits.append(f"{format_number(s['distance_km'], 2)} km")
            if s.get("avg_pace") and name in {"Running", "Walking"}:
                bits.append(f"avg {format_pace(s['avg_pace'])}")
            lines.append(f"• <b>{h(name)}</b>: " + ", ".join(bits))
    if stats["muscle_groups"]:
        lines.append("\nMuscle groups (days trained): " + h(", ".join(f"{k} {v}" for k, v in stats["muscle_groups"].items())))
    return lines


def weekly_message(report: dict, ai_text: Optional[str]) -> str:
    c = report["consistency"]
    lines = ["📈 <b>WEEKLY ANALYSIS</b>",
             f"<i>{format_date(report['week_start'])} – {format_date(report['week_end'])}</i>", ""]
    lines += period_block(report["current"])
    target = f" ({c['percent_of_target']}% of your {c['target_days']}-day target)" if c.get("target_days") else ""
    lines.append(f"\nConsistency: {c['active_days']}/7 days{target}")
    if report["changes"]:
        lines += ["", "<b>vs previous week</b>"] + [f"• {h(format_change(x))}" for x in report["changes"][:10]]
    elif report["previous"]["total_exercises"] == 0:
        lines += ["", "<i>No data for the previous week, so no comparison yet.</i>"]
    if ai_text:
        lines += ["", "🧠 <b>Analysis</b>", h(ai_text)]
    return "\n".join(lines)


def monthly_message(report: dict, ai_text: Optional[str], prs_this_month: int) -> str:
    lines = [f"🗓 <b>MONTHLY ANALYSIS — {report['start'].strftime('%B %Y')}</b>", ""]
    lines += period_block(report["current"])
    if report["weeks"]:
        lines.append("\nActive days per week: " + ", ".join(
            f"{w['week_start'].strftime('%d %b')}: {w['active_days']}" for w in report["weeks"]))
    lines.append(f"Personal records set: {prs_this_month}")
    if report["changes"]:
        lines += ["", "<b>vs previous month</b>"] + [f"• {h(format_change(x))}" for x in report["changes"][:10]]
    elif report["previous"]["total_exercises"] == 0:
        lines += ["", "<i>No data for the previous month, so no comparison yet.</i>"]
    if ai_text:
        lines += ["", "🧠 <b>Analysis</b>", h(ai_text)]
    return "\n".join(lines)


def progress_message(lt: dict, ai_text: Optional[str]) -> str:
    if not lt.get("has_data"):
        return "📭 No workouts logged yet, so there's no progress to analyse. Log your first workout to start!"
    lines = ["🚀 <b>LONG-TERM PROGRESS</b>",
             f"Tracking since {format_date(lt['first_log'])} ({lt['span_days']} days)",
             f"Active days: {lt['total_active_days']} · Exercises logged: {lt['total_exercises']}", ""]
    if lt["monthly_active_days"]:
        lines.append("Active days per month: " + ", ".join(f"{m}: {n}" for m, n in lt["monthly_active_days"].items()))
    if lt["changes"]:
        lines += ["", "<b>First 4 weeks → last 4 weeks</b>"] + [f"• {h(format_change(x))}" for x in lt["changes"][:12]]
    else:
        lines += ["", "<i>Need at least 5 weeks of history for a first-vs-recent comparison.</i>"]
    if ai_text:
        lines += ["", "🧠 <b>Analysis</b>", h(ai_text)]
    return "\n".join(lines)


def correction_preview(old: dict, new: Optional[dict]) -> str:
    if new is None:
        return f"🗑 Delete this record?\n\n• {one_line(old)} — {format_date(old['date'])}"
    return (f"✏️ <b>Apply this correction?</b>\n\nBefore: {one_line(old)} — {format_date(old['date'])}\n"
            f"After:  {one_line(new)} — {format_date(new['date'])}\n\n"
            "<i>The original stays in history, marked as superseded.</i>")
