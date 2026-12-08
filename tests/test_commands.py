"""Telegram command handling and the end-to-end conversational flows."""
import json
from datetime import datetime

import pytest

from app import create_app
from database.schema import EXERCISE_LOGS, FITNESS_PROFILE
from tests.conftest import USER_ID, callback_update, ex, message_update, parsed

WALK = parsed(ex("Walking", "Cardio", distance=3, distance_unit="km", duration=30, duration_unit="min"))
PUSH20 = parsed(ex("Push-ups", "Chest", reps=20))


def send(container, text, uid=[100]):
    uid[0] += 1
    container.handler.handle_update(message_update(uid[0], text))


def test_start_and_help(container, telegram):
    send(container, "/start")
    assert "Welcome" in telegram.last and "missing" in telegram.last
    send(container, "/help")
    for cmd in ["/log", "/today", "/summary", "/recent", "/weekly", "/monthly", "/progress", "/recommend", "/plan",
                "/records", "/history", "/rest", "/profile", "/editprofile", "/cancel", "/chart"]:
        assert cmd in telegram.last


def test_spec_conversation(container, gemini, telegram):
    gemini.queue(WALK, PUSH20)
    send(container, "Today I walked 3 km in 30 minutes.")
    assert "Walking recorded" in telegram.last and "Distance: 3 km" in telegram.last
    assert "Duration: 30 min" in telegram.last and "Average pace: 10:00 min/km" in telegram.last
    send(container, "I also did 20 pushups.")
    assert "Push-ups recorded" in telegram.last and "Repetitions: 20" in telegram.last
    send(container, "/today")
    assert "YOUR DAILY FITNESS SUMMARY" in telegram.last and "Total exercises: 2" in telegram.last
    assert "saved to Google Sheets" in telegram.last
    rows = container.backend.get_rows(EXERCISE_LOGS)
    assert [r["Exercise_Name"] for r in rows] == ["Walking", "Push-ups"]
    daily = container.backend.get_rows("Daily_Summary")
    assert daily[0]["Total_Pushups"] == 20 and daily[0]["Walking_Distance"] == 3.0


def test_clarification_flow(container, gemini, telegram):
    gemini.queue(parsed(ex("Push-ups", "Chest")),  # no count -> question
                 lambda prompt: parsed(ex("Push-ups", "Chest", sets=3, reps=12)) if "3 sets of 12" in prompt else None)
    send(container, "did some pushups")
    assert "How many push-ups" in telegram.last
    assert container.backend.get_rows(EXERCISE_LOGS) == []
    send(container, "3 sets of 12")
    assert "Push-ups recorded" in telegram.last and "3 × 12" in telegram.last


def test_correction_flow_keeps_history(container, gemini, telegram):
    gemini.queue(PUSH20, parsed(intent="correction", correction={
        "action": "update", "target_exercise": "Push-ups", "target_date": None, "new_values": {"reps": 25}}))
    send(container, "20 pushups")
    send(container, "actually it was 25")
    assert "Apply this correction" in telegram.last
    container.handler.handle_update(callback_update(900, "fix:yes"))
    assert "Correction saved" in telegram.last
    rows = container.exercises.list(USER_ID, include_inactive=True)
    assert [(r["total_reps"], r["status"]) for r in rows] == [(20, "superseded"), (25, "active")]
    assert rows[1]["corrects"] == rows[0]["log_id"]


def test_delete_and_undo(container, gemini, telegram):
    gemini.queue(PUSH20, parsed(intent="correction", correction={"action": "delete", "target_exercise": None}))
    send(container, "20 pushups")
    send(container, "delete that")
    container.handler.handle_update(callback_update(901, "fix:yes"))
    assert "Deleted" in telegram.last and container.exercises.list(USER_ID) == []
    gemini.queue(WALK)
    send(container, "walked 3 km in 30 min")
    send(container, "/undo")
    assert "Undone" in telegram.last and container.exercises.list(USER_ID) == []
    assert len(container.exercises.list(USER_ID, include_inactive=True)) == 2


def test_new_personal_record_announced(container, gemini, telegram):
    gemini.queue(parsed(ex("Push-ups", sets=2, reps=15)), parsed(ex("Push-ups", sets=1, reps=22)))
    send(container, "2x15 pushups")
    assert "personal record" not in telegram.last  # first value is a baseline
    send(container, "22 pushups in one set")
    assert "New personal record" in telegram.last and "previous: 15" in telegram.last
    send(container, "/records")
    assert "Max reps in one set: 22 reps" in telegram.last


def test_wellness_with_pain(container, gemini, telegram):
    gemini.queue(parsed(intent="wellness", wellness={"fatigue": 3, "sore_muscle_groups": [], "pain_or_injury": True,
                                                     "notes": "knee pain"}))
    send(container, "my knee hurts")
    assert "don't train through pain" in telegram.last
    assert container.backend.get_rows("Wellness_Logs")[0]["Pain_Reported"] == "TRUE"


def test_rest_command(container, gemini, telegram):
    send(container, "/rest feeling tired")
    assert "Rest day recorded" in telegram.last
    send(container, "/rest")
    assert "already logged" in telegram.last
    send(container, "/today")
    assert "rest day" in telegram.last.lower()


def test_profile_commands(container, telegram):
    send(container, "/editprofile weight 70")
    assert "updated to <b>70</b>" in telegram.last
    send(container, "/editprofile age 5")
    assert "between 13 and 100" in telegram.last
    send(container, "/editprofile")
    container.handler.handle_update(callback_update(902, "pf:height_cm"))
    assert "Height" in telegram.last
    send(container, "5'10\"")
    assert "177.8" in telegram.last
    container.handler.handle_update(callback_update(903, "pv:experience:beginner"))
    send(container, "/profile")
    assert "beginner" in telegram.last and "70 kg" in telegram.last and "Dumbbells" in telegram.last
    assert len(container.backend.get_rows(FITNESS_PROFILE)) == 3  # append-only history


def test_cancel_clears_pending(container, gemini, telegram):
    gemini.queue(parsed(ex("Walking", "Cardio")))
    send(container, "went walking")
    send(container, "/cancel")
    assert "Cancelled" in telegram.last
    assert container.state.get(USER_ID, "pending_clarification") is None


def test_history_recent_chart(container, gemini, telegram):
    gemini.queue(PUSH20)
    send(container, "20 pushups")
    send(container, "/recent")
    assert "Push-ups" in telegram.last
    send(container, "/history 30")
    assert "last 30 day" in telegram.last
    send(container, "/history abc")
    assert "Usage" in telegram.last
    send(container, "/chart pushups")
    assert telegram.photos and telegram.photos[-1]["png"].startswith(b"\x89PNG")
    send(container, "/chart cycling")
    assert "don't have any logged Cycling" in telegram.last


def test_analysis_commands(container, gemini, telegram):
    gemini.queue(PUSH20)
    send(container, "20 pushups")
    for cmd, marker in [("/summary", "TODAY'S FITNESS SUMMARY"), ("/weekly", "WEEKLY ANALYSIS"),
                        ("/monthly", "MONTHLY ANALYSIS"), ("/progress", "LONG-TERM PROGRESS")]:
        send(container, cmd)
        assert marker in telegram.last and gemini.text_response in telegram.last
    assert container.backend.get_rows("Weekly_Progress")[0]["Total_Repetitions"] == 20
    assert container.backend.get_rows("Monthly_Progress")[0]["Active_Days"] == 1


def test_unauthorized_user_blocked(container, gemini, telegram):
    container.handler.handle_update(message_update(500, "20 pushups", user_id=999))
    assert "private" in telegram.last and "999" in telegram.last
    assert gemini.calls == [] and container.backend.get_rows(EXERCISE_LOGS) == []


def test_group_chats_ignored(container, telegram):
    upd = message_update(501, "/today")
    upd["message"]["chat"]["type"] = "group"
    container.handler.handle_update(upd)
    assert telegram.messages == []


def test_ai_outage_is_graceful(container, gemini, telegram):
    gemini.fail = True
    send(container, "20 pushups")
    assert "temporarily unavailable" in telegram.last and "Traceback" not in telegram.all_text()
    assert container.backend.get_rows(EXERCISE_LOGS) == []


def test_unexpected_error_hides_internals(container, telegram, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("secret internal detail")

    monkeypatch.setattr(container.workout, "handle_text", boom)
    send(container, "anything")
    assert "Something went wrong" in telegram.last and "secret internal" not in telegram.all_text()


def test_rate_limit(container, telegram, config):
    container.handler.limiter.max_events = 2
    for _ in range(3):
        send(container, "/help")
    assert "very quickly" in telegram.last


def test_unknown_command_and_non_text(container, telegram):
    send(container, "/dance")
    assert "Unknown command" in telegram.last
    upd = message_update(600, "")
    upd["message"].pop("text")
    container.handler.handle_update(upd)
    assert "text messages only" in telegram.last


def test_daily_report(container, gemini, telegram):
    gemini.queue(PUSH20)
    send(container, "20 pushups")
    gemini.queue({"type": "workout", "focus": "Legs", "exercises": [{"name": "Squats", "muscle_group": "Legs",
                                                                     "sets": 3, "reps": "12", "rest_seconds": 60}]})
    now = datetime.now(container.config.tz).replace(hour=21, minute=5)
    result = container.notifications.run_due_reports(now=now)
    assert result["sent"] == [USER_ID]
    for section in ["1. Today's activity", "2. Compared", "3. Progress", "4. Recovery", "5. Tomorrow", "6. Motivation"]:
        assert section in telegram.last
    # idempotent: never sent twice on the same day
    assert container.notifications.run_due_reports(now=now)["sent"] == []
    # before report time nothing is sent
    assert container.notifications.run_due_reports(now=now.replace(hour=8))["sent"] == []


def test_daily_report_without_history_explains_limitation(container, telegram):
    text = container.notifications.build_report(USER_ID, datetime.now(container.config.tz).date())
    assert "don't have enough workout history" in text


# ---- Flask endpoints ---------------------------------------------------------------------------
@pytest.fixture
def client(config, container):
    app = create_app(config, container, start_background=False, synchronous=True)
    return app.test_client()


def test_health_endpoints_do_not_leak_secrets(client, config):
    assert client.get("/").get_json()["status"] == "ok"
    resp = client.get("/health")
    body = json.dumps(resp.get_json())
    assert resp.status_code == 200
    for secret in [config.telegram_bot_token, config.gemini_api_key, config.telegram_webhook_secret, config.cron_secret]:
        assert secret not in body


def test_webhook_secret_and_dedup(client, config, gemini, telegram):
    upd = message_update(7001, "/help")
    assert client.post("/webhook", json=upd).status_code == 403
    assert client.post("/webhook", json=upd, headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"}).status_code == 403
    headers = {"X-Telegram-Bot-Api-Secret-Token": config.telegram_webhook_secret}
    assert client.post("/webhook", json={"nope": 1}, headers=headers).status_code == 400
    r1 = client.post("/webhook", json=upd, headers=headers)
    r2 = client.post("/webhook", json=upd, headers=headers)
    assert r1.status_code == 200 and r2.get_json()["duplicate"] is True
    assert len(telegram.messages) == 1


def test_cron_endpoint(client, config):
    assert client.post("/tasks/daily-report").status_code == 403
    resp = client.post("/tasks/daily-report?force=1", headers={"X-Cron-Secret": config.cron_secret})
    assert resp.status_code == 200 and resp.get_json()["sent"] == 1
