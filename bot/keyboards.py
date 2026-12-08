"""Inline keyboards. callback_data must stay under 64 bytes."""
from __future__ import annotations

from database.profile_repository import PROFILE_FIELDS


def _kb(rows: list[list[tuple[str, str]]]) -> dict:
    return {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row] for row in rows]}


def undo(batch_id: str) -> dict:
    return _kb([[("↩️ Undo", f"undo:{batch_id}")]])


def confirm_duplicate() -> dict:
    return _kb([[("✅ Save anyway", "dup:save"), ("❌ Don't save", "dup:skip")]])


def confirm_correction() -> dict:
    return _kb([[("✅ Apply change", "fix:yes"), ("❌ Cancel", "fix:no")]])


def confirm_rest_with_exercises() -> dict:
    return _kb([[("✅ Log rest day anyway", "rest:yes"), ("❌ Cancel", "rest:no")]])


def profile_fields() -> dict:
    items = [(f.label, f"pf:{key}") for key, f in PROFILE_FIELDS.items()]
    rows = [items[i:i + 2] for i in range(0, len(items), 2)]
    rows.append([("✖️ Done", "pf:__done")])
    return _kb(rows)


def experience_choices() -> dict:
    return _kb([[("Beginner", "pv:experience:beginner"), ("Intermediate", "pv:experience:intermediate"),
                 ("Advanced", "pv:experience:advanced")]])


def report_choices() -> dict:
    return _kb([[("On", "pv:daily_report:on"), ("Off", "pv:daily_report:off")]])


def chart_choices() -> dict:
    return _kb([[("Push-ups", "chart:pushups"), ("Pull-ups", "chart:pullups"), ("Squats", "chart:squats")],
                [("Running", "chart:running"), ("Walking", "chart:walking"), ("Body weight", "chart:weight")],
                [("Weekly consistency", "chart:consistency")]])


def after_recommendation() -> dict:
    return _kb([[("📅 Full 7-day plan", "cmd:plan"), ("📊 This week", "cmd:weekly")]])
