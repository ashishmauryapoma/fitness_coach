"""Exercise parsing: single/multiple exercises, missing measurements, units, dates."""
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from ai.exercise_parser import ExerciseParser, interpret_parser_output
from ai.gemini_client import GeminiError, parse_json_response
from tests.conftest import FakeGemini, ex, parsed

TODAY = date(2026, 12, 8)


def test_spec_example_multiple_exercises():
    raw = parsed(ex("Push-ups", "Chest", sets=3, reps=15),
                 ex("Walking", "Cardio", distance=2, distance_unit="km", duration=20, duration_unit="min"))
    result = interpret_parser_output(raw, TODAY)
    assert not result.questions
    push, walk = result.entries
    assert (push.name, push.category, push.sets, push.reps_per_set, push.total_reps) == ("Push-ups", "Chest", 3, [15, 15, 15], 45)
    assert push.weight_kg is None and push.distance_km is None and push.duration_minutes is None
    assert (walk.name, walk.category, walk.distance_km, walk.duration_minutes) == ("Walking", "Cardio", 2.0, 20.0)
    assert walk.sets is None and walk.reps_per_set is None and walk.total_reps is None


@pytest.mark.parametrize("item,expected", [
    (ex("pushups", sets=3, reps=15), ("Push-ups", 45)),
    (ex("pull ups", reps=5), ("Pull-ups", 5)),
    (ex("squats", reps=20), ("Squats", 20)),
])
def test_names_are_canonicalised(item, expected):
    entry = interpret_parser_output(parsed(item), TODAY).entries[0]
    assert (entry.name, entry.total_reps) == expected


def test_bare_count_does_not_invent_sets():
    entry = interpret_parser_output(parsed(ex("Pull-ups", reps=5)), TODAY).entries[0]
    assert entry.total_reps == 5 and entry.sets is None and entry.reps_per_set is None


def test_varied_reps_per_set():
    entry = interpret_parser_output(parsed(ex("Dumbbell Curls", reps_per_set=[12, 10, 8], weight=5, weight_unit="kg")), TODAY).entries[0]
    assert entry.sets == 3 and entry.total_reps == 30 and entry.weight_kg == 5.0
    assert entry.category == "Arms"


def test_unit_conversions():
    raw = parsed(ex("Running", distance=2, distance_unit="mi", duration=0.5, duration_unit="h"),
                 ex("Plank", duration=60, duration_unit="s"),
                 ex("Dumbbell Press", sets=3, reps=10, weight=25, weight_unit="lb"),
                 ex("Walking", distance=1500, distance_unit="m", duration=20, duration_unit="min"))
    run, plank, press, walk = interpret_parser_output(raw, TODAY).entries
    assert run.distance_km == pytest.approx(3.219, abs=0.001) and run.duration_minutes == 30
    assert plank.duration_minutes == 1.0
    assert press.weight_kg == pytest.approx(11.34, abs=0.01)
    assert walk.distance_km == 1.5


@pytest.mark.parametrize("item", [
    ex("Push-ups"),                                     # no count at all
    ex("Walking"),                                      # no distance or time
    ex("Plank"),                                        # no hold time
    ex("Running", distance=5),                          # distance without unit
    ex("Plank", duration=60),                           # duration without unit
    ex("Squats", sets=3),                               # sets but no reps
])
def test_missing_measurements_ask_instead_of_guessing(item):
    result = interpret_parser_output(parsed(item), TODAY)
    assert result.entries == [] and result.questions


def test_ambiguous_item_blocks_whole_message():
    raw = parsed(ex("Push-ups", reps=20), ex("Walking"))
    result = interpret_parser_output(raw, TODAY)
    assert result.entries == [] and len(result.questions) == 1


def test_model_clarification_question_is_used():
    raw = parsed(clarification_needed=True, clarification_question="How many push-ups did you do?")
    result = interpret_parser_output(raw, TODAY)
    assert result.questions[0] == "How many push-ups did you do?"


def test_relative_dates_and_future_dates():
    yesterday = interpret_parser_output(parsed(ex("Squats", reps=20), date="2026-12-07"), TODAY).entries[0]
    assert yesterday.date == date(2026, 12, 7)
    future = interpret_parser_output(parsed(ex("Squats", reps=20, date="2026-12-20")), TODAY)
    assert future.entries == [] and "future" in future.questions[0]


def test_non_exercise_intents():
    assert interpret_parser_output(parsed(intent="other"), TODAY).entries == []
    q = interpret_parser_output(parsed(intent="question"), TODAY)
    assert q.intent == "question" and not q.questions
    corr = interpret_parser_output(parsed(intent="correction", correction={"action": "update", "new_values": {"reps": 25}}), TODAY)
    assert corr.intent == "correction" and corr.correction["new_values"]["reps"] == 25


def test_wellness_extraction():
    raw = parsed(intent="wellness", wellness={"fatigue": 4, "sore_muscle_groups": ["legs", "abs"],
                                               "pain_or_injury": False, "notes": "tired"})
    result = interpret_parser_output(raw, TODAY)
    assert result.wellness == {"fatigue": 4, "sore_groups": ["Legs", "Core"], "pain": False, "notes": "tired"}


def test_invalid_intent_and_garbage_items_are_handled():
    result = interpret_parser_output({"intent": "hack", "exercises": ["x", 3]}, TODAY)
    assert result.intent == "other" and result.entries == []
    with pytest.raises(GeminiError):
        interpret_parser_output(["not", "a", "dict"], TODAY)


def test_parser_calls_gemini_with_date_context():
    gemini = FakeGemini()
    gemini.queue(parsed(ex("Running", distance=2, distance_unit="km", duration=15, duration_unit="min")))
    parser = ExerciseParser(gemini)
    now = datetime(2026, 12, 8, 19, 30, tzinfo=ZoneInfo("Asia/Kolkata"))
    result = parser.parse("Ran 2 km in 15 minutes", now, ["Walking"])
    assert result.entries[0].distance_km == 2.0
    prompt = gemini.calls[0][1]
    assert "2026-12-08" in prompt and "Tuesday" in prompt and "Ran 2 km" in prompt


def test_force_log_turns_chitchat_into_question():
    gemini = FakeGemini()
    gemini.queue(parsed(intent="other"))
    result = ExerciseParser(gemini).parse("hello", datetime(2026, 12, 8, tzinfo=ZoneInfo("UTC")), force_log=True)
    assert result.questions


def test_json_response_parsing():
    assert parse_json_response('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json_response('Here you go: {"a": 2} thanks') == {"a": 2}
    with pytest.raises(GeminiError):
        parse_json_response("no json here")
