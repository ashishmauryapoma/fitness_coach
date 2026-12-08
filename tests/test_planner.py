"""Workout recommendation generation and the deterministic safety layer."""
from datetime import date, timedelta


from ai import plan_safety
from ai.workout_planner import WorkoutPlanner
from tests.conftest import USER_ID, FakeGemini, message_update

NO_RECOVERY_ISSUES = {"pain_reported": False, "sore_muscle_groups": [], "rest_recommended": False, "rest_reasons": []}


def item(name, group, sets=3, reps="10-12", weight=None):
    return {"name": name, "muscle_group": group, "sets": sets, "reps": reps, "weight_kg": weight,
            "rest_seconds": 60, "explanation": "because"}


def test_beginner_caps_and_default_warmup():
    day = {"type": "workout", "exercises": [item("Push-ups", "Chest", sets=6), item("Squats", "Legs", sets=5)]}
    safe, notes = plan_safety.apply_day_safety(day, {"experience": "beginner"}, NO_RECOVERY_ISSUES, {})
    assert all(e["sets"] <= 3 for e in safe["exercises"])
    assert safe["warmup"] and safe["cooldown"] and safe["estimated_duration_minutes"] > 0
    assert any("capped" in n for n in notes)


def test_unknown_experience_treated_as_beginner():
    assert plan_safety.experience_level({}) == "beginner"


def test_sore_groups_removed_and_pain_forces_recovery():
    day = {"type": "workout", "exercises": [item("Squats", "Legs"), item("Push-ups", "Chest")]}
    safe, notes = plan_safety.apply_day_safety(day, {"experience": "intermediate"},
                                               {"sore_muscle_groups": ["Legs"], "pain_reported": False}, {})
    assert [e["name"] for e in safe["exercises"]] == ["Push-ups"] and "Removed Squats" in notes[0]
    safe, notes = plan_safety.apply_day_safety(day, {}, {"pain_reported": True}, {})
    assert safe["type"] == "recovery" and "professional" in notes[0]


def test_weight_progression_is_limited_to_logged_best():
    day = {"type": "workout", "exercises": [item("Dumbbell Curls", "Arms", weight=15), item("Shoulder Press", "Shoulders", weight=10)]}
    safe, _ = plan_safety.apply_day_safety(day, {"experience": "intermediate"}, NO_RECOVERY_ISSUES, {"Dumbbell Curls": 7.5})
    curls, press = safe["exercises"]
    assert curls["weight_kg"] == 10.0          # 7.5 + 2.5 max
    assert press["weight_kg"] is None and press["weight_note"]  # nothing logged -> no invented load


def test_session_trimmed_to_preferred_duration():
    exercises = [item(n, g, sets=4) for n, g in [("Push-ups", "Chest"), ("Dumbbell Rows", "Back"), ("Squats", "Legs"),
                                                 ("Shoulder Press", "Shoulders"), ("Dumbbell Curls", "Arms"), ("Plank", "Core")]]
    safe, notes = plan_safety.apply_day_safety({"type": "workout", "exercises": exercises},
                                               {"experience": "advanced", "workout_duration_minutes": "20"}, NO_RECOVERY_ISSUES, {})
    assert safe["estimated_duration_minutes"] <= 24 or len(safe["exercises"]) == 2
    assert any("fit your 20-minute" in n for n in notes)


def test_week_safety_enforces_rest_days_and_dates():
    start = date(2026, 12, 9)
    days = [{"day_number": i, "type": "workout", "exercises": [item("Push-ups", "Chest", sets=2)]} for i in range(1, 8)]
    safe, notes = plan_safety.apply_week_safety(days, {"experience": "beginner", "workout_days_per_week": "4"},
                                                NO_RECOVERY_ISSUES, {}, start)
    assert len(safe) == 7 and safe[0]["date"] == "2026-12-09" and safe[6]["date"] == "2026-12-15"
    assert sum(d["type"] == "workout" for d in safe) <= 4
    assert any("training days" in n for n in notes)


def test_week_avoids_same_group_on_consecutive_days():
    start = date(2026, 12, 9)
    days = [{"day_number": 1, "type": "workout", "exercises": [item("Squats", "Legs"), item("Push-ups", "Chest")]},
            {"day_number": 2, "type": "workout", "exercises": [item("Lunges", "Legs"), item("Dumbbell Rows", "Back")]}]
    safe, _ = plan_safety.apply_week_safety(days, {"experience": "intermediate"}, NO_RECOVERY_ISSUES, {}, start)
    assert [e["name"] for e in safe[1]["exercises"]] == ["Dumbbell Rows"]
    assert safe[2]["type"] == "rest"  # missing days filled with rest


def ctx(**over):
    c = {"profile": {"experience": "beginner", "equipment": "Dumbbells"}, "recovery": dict(NO_RECOVERY_ISSUES),
         "best_weights": {}, "data_basis": {"logged_days_last_30": 3}}
    c.update(over)
    return c


def test_planner_next_day_applies_safety():
    g = FakeGemini()
    g.queue({"type": "workout", "focus": "Upper body", "reasoning": "Based on your logs.",
             "warmup": ["Jog 5 min"], "exercises": [item("Push-ups", "Chest", sets=5)], "cooldown": ["Stretch"]})
    plan = WorkoutPlanner(g).next_day(ctx(), date(2026, 12, 9))
    assert plan["exercises"][0]["sets"] == 3 and plan["reasoning"] == "Based on your logs."
    assert plan["date"] == "2026-12-09"


def test_planner_forces_recovery_when_needed():
    g = FakeGemini()
    g.queue({"type": "workout", "exercises": [item("Squats", "Legs")]})
    recovery = dict(NO_RECOVERY_ISSUES, rest_recommended=True, rest_reasons=["7 consecutive training days"])
    plan = WorkoutPlanner(g).next_day(ctx(recovery=recovery), date(2026, 12, 9))
    assert plan["type"] == "recovery" and "7 consecutive" in plan["safety_adjustments"][0]
    assert "Recovery is insufficient" in g.calls[0][1]


def test_recommendation_explains_missing_data(container, gemini, telegram):
    gemini.queue({"type": "workout", "focus": "Full body", "reasoning": "No history yet.",
                  "exercises": [item("Squats", "Legs"), item("Push-ups", "Chest")]})
    container.handler.handle_update(message_update(1, "/recommend"))
    text = telegram.last
    assert "No workouts logged in the last 30 days" in text and "Profile incomplete" in text
    assert "not medical advice" in text
    assert container.backend.get_rows("AI_Recommendations")[0]["Rec_Type"] == "next_day"


def test_seven_day_plan_stored(container, gemini, telegram):
    for i in range(3):
        container.exercises.add_entries(USER_ID, [], source="t")
    days = [{"day_number": i, "date": "x", "type": "workout" if i % 2 else "rest", "focus": "f",
             "exercises": [item("Push-ups", "Chest", sets=2)] if i % 2 else []} for i in range(1, 8)]
    gemini.queue({"weekly_notes": "Balanced week", "days": days})
    container.handler.handle_update(message_update(1, "/plan"))
    assert "7-DAY WORKOUT PLAN" in telegram.last and "Day 7" in telegram.last
    rows = container.backend.get_rows("Workout_Plans")
    assert len(rows) == 7 and len({r["Plan_ID"] for r in rows}) == 1


def test_context_uses_only_logged_data(container):
    today = container.recommendations.today()
    container.exercises.backend.append_rows("Exercise_Logs", [])
    from database.exercise_repository import entry_to_row
    from utils.validators import ExerciseEntry
    from datetime import datetime

    e = ExerciseEntry(name="Dumbbell Curls", category="Arms", date=today - timedelta(days=1), sets=3,
                      reps_per_set=[10, 10, 10], total_reps=30, weight_kg=6.0)
    now = datetime.now(container.config.tz)
    container.backend.append_rows("Exercise_Logs", [entry_to_row(USER_ID, e, log_id="EX-x", timestamp=now,
                                                                 created_at=now, source="t")])
    c = container.recommendations.build_context(USER_ID)
    assert c["best_weights"] == {"Dumbbell Curls": 6.0}
    assert c["data_basis"]["logged_days_last_30"] == 1
    assert c["last_7_days_log"][0]["logged"] == ["Dumbbell Curls 3x10/10/10 @6kg"]
