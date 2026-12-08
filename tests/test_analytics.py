"""Progress calculations, PRs, weekly/monthly summaries, recovery and charts."""
from datetime import date, timedelta

import pytest

from analytics import calculations as calc
from analytics import charts, progress
from tests.conftest import record

MON = date(2026, 11, 30)  # a Monday


@pytest.fixture
def history():
    return [
        record("Push-ups", MON, reps_per_set=[15, 15, 15]),
        record("Walking", MON, distance_km=3.0, duration_minutes=30.0),
        record("Push-ups", MON + timedelta(days=2), reps_per_set=[18, 16]),
        record("Running", MON + timedelta(days=2), distance_km=2.0, duration_minutes=15.0),
        record("Dumbbell Curls", MON + timedelta(days=3), reps_per_set=[12, 12, 12], weight_kg=5.0),
        record("Dumbbell Curls", MON + timedelta(days=5), reps_per_set=[10, 10, 10], weight_kg=7.5),
        record("Running", MON + timedelta(days=5), distance_km=3.0, duration_minutes=21.0),
        record("Plank", MON + timedelta(days=5), duration_minutes=1.0, sets=3),
        record("Rest Day", MON + timedelta(days=6), category="Rest"),
        record("Push-ups", MON + timedelta(days=7), reps_per_set=[20], status="superseded"),
    ]


def test_totals_ignore_rest_and_inactive(history):
    assert calc.total_reps(history, "Push-ups") == 45 + 34
    assert calc.reps_by_exercise(history) == {"Push-ups": 79, "Dumbbell Curls": 66}
    assert calc.daily_rep_totals(history)[MON] == {"Push-ups": 45}
    assert calc.weekly_rep_totals(history) == {MON: {"Push-ups": 79, "Dumbbell Curls": 66}}


def test_frequency_and_distance(history):
    assert calc.exercise_frequency(history)["Push-ups"] == 2
    assert calc.muscle_group_frequency(history)["Cardio"] == 3
    assert calc.distance_by_exercise(history) == {"Walking": 3.0, "Running": 5.0}
    assert calc.distance_progression(history, "running") == [(MON + timedelta(days=2), 2.0), (MON + timedelta(days=5), 3.0)]


def test_pace(history):
    assert calc.pace_min_per_km(3, 30) == 10.0
    assert calc.pace_min_per_km(0, 30) is None
    assert [p for _, p in calc.pace_progression(history, "Running")] == [7.5, 7.0]
    assert calc.average_pace(history, "Running") == pytest.approx(7.2)


def test_timed_hold_duration_counts_every_set(history):
    plank = [r for r in history if r["name"] == "Plank"][0]
    assert calc.effective_duration(plank) == 3.0
    assert calc.total_duration(history) == 30 + 15 + 21 + 3


def test_average_workout_duration_only_uses_days_with_time(history):
    avg = calc.average_workout_duration(history)
    assert avg["active_days"] == 4 and avg["days_with_duration"] == 3
    assert avg["average_minutes"] == pytest.approx((30 + 15 + 24) / 3, abs=0.1)


def test_weekly_consistency(history):
    c = calc.weekly_consistency(history, MON, target_days=4)
    assert c["active_days"] == 4 and c["percent_of_week"] == pytest.approx(57.1) and c["percent_of_target"] == 100.0


def test_personal_records(history):
    prs = calc.compute_personal_records(history)
    assert prs[("max_reps_single_set", "Push-ups")]["value"] == 18
    assert prs[("max_weight", "Dumbbell Curls")]["value"] == 7.5
    assert prs[("longest_distance", "Running")]["value"] == 3.0
    assert prs[("longest_distance", "Walking")]["value"] == 3.0
    assert prs[("best_pace", "Running")]["value"] == 7.0
    assert prs[("longest_hold", "Plank")]["value"] == 60
    # superseded record (20 reps) must not count
    assert all(p["value"] != 20 for p in prs.values())


def test_new_record_detection():
    stored = {("max_reps_single_set", "Push-ups"): {"value": 18}, ("best_pace", "Running"): {"value": 7.0}}
    computed = {("max_reps_single_set", "Push-ups"): {"type": "max_reps_single_set", "exercise": "Push-ups", "value": 20},
                ("best_pace", "Running"): {"type": "best_pace", "exercise": "Running", "value": 7.2},
                ("max_weight", "Dumbbell Curls"): {"type": "max_weight", "exercise": "Dumbbell Curls", "value": 5}}
    new = {(p["type"], p["exercise"]): p for p in calc.new_personal_records(stored, computed)}
    assert new[("max_reps_single_set", "Push-ups")]["previous"] == 18
    assert ("best_pace", "Running") not in new  # slower pace is not a record
    assert new[("max_weight", "Dumbbell Curls")]["previous"] is None


def test_calories_only_with_enough_information(history):
    walk = [r for r in history if r["name"] == "Walking"][0]
    pushups = [r for r in history if r["name"] == "Push-ups"][0]
    assert calc.estimate_calories(walk, None) is None
    assert calc.estimate_calories(pushups, 70) is None  # no duration logged
    assert calc.estimate_calories(walk, 70) == round(4.3 * 70 * 0.5)  # 6 km/h walk -> MET 4.3
    cell = progress.calories_cell(calc.estimate_day_calories(calc.on_day(history, MON), 70))
    assert "estimate" in cell and "1 of 2" in cell
    assert "Not estimated" in progress.calories_cell(calc.estimate_day_calories(calc.on_day(history, MON), None))


def test_percent_change():
    assert calc.percent_change(10, 12) == 20.0
    assert calc.percent_change(0, 5) is None and calc.percent_change(None, 5) is None


def test_day_summary_row(history):
    summary = progress.day_summary(history, MON, 70)
    row = progress.daily_summary_row(summary)
    assert row["Total_Exercises"] == 2 and row["Total_Pushups"] == 45 and row["Walking_Distance"] == 3.0
    assert row["Activity_Status"] == "Active" and row["Muscle_Groups_Trained"] == "Cardio, Chest"
    rest = progress.day_summary(history, MON + timedelta(days=6), 70)
    assert rest["status"] == "Rest day"
    assert progress.day_summary(history, MON + timedelta(days=1), 70)["status"] == "No activity logged"


def test_weekly_summary_compares_like_for_like(history):
    week2 = MON + timedelta(days=7)
    more = history + [record("Push-ups", week2, reps_per_set=[20, 20]),
                      record("Running", week2 + timedelta(days=1), distance_km=3.0, duration_minutes=19.5)]
    report = progress.weekly_report(more, week2, 3, week2 + timedelta(days=6))
    assert report["current"]["active_days"] == 2
    changes = {(c["exercise"], c["metric"]): c for c in report["changes"]}
    assert changes[("Push-ups", "best set (reps)")]["current"] == 20
    assert changes[("Running", "avg pace (min/km)")]["improved"] is True
    # never compares across exercises
    assert all(c["exercise"] in {"Push-ups", "Running"} for c in report["changes"])
    assert report["consistency"]["percent_of_target"] == pytest.approx(66.7)


def test_monthly_and_long_term(history):
    rep = progress.monthly_report(history, date(2026, 12, 1), date(2026, 12, 8))
    assert rep["month"] == "2026-12" and rep["current"]["active_days"] == 3  # Dec 2, 3 and 5
    lt = progress.long_term_progress(history, date(2026, 12, 8))
    assert lt["has_data"] and lt["first_log"] == MON and lt["changes"] == []  # < 5 weeks
    assert progress.long_term_progress([], date(2026, 12, 8)) == {"has_data": False}


def test_recovery_status_flags():
    today = date(2026, 12, 8)
    recs = [record("Squats", today - timedelta(days=i), reps_per_set=[10, 10, 10]) for i in range(7)]
    status = progress.recovery_status(recs, [], today)
    assert status["rest_recommended"] and status["consecutive_training_days"] == 7
    status = progress.recovery_status(recs[:1], [{"date": today, "fatigue": 2, "sore_groups": ["Legs"], "pain": True}], today)
    assert status["pain_reported"] and status["sore_muscle_groups"] == ["Legs"]
    assert status["days_since_muscle_group"]["Legs"] == 0


def test_charts_render_png(history):
    png, caption = charts.build_chart("pushups", history, date(2026, 12, 8))
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and "Push-ups" in caption
    png, _ = charts.build_chart("running", history, date(2026, 12, 8))
    assert png.startswith(b"\x89PNG")
    png, _ = charts.build_chart("weight", history, date(2026, 12, 8), [(MON, "70"), (MON + timedelta(days=5), "69.5")])
    assert png.startswith(b"\x89PNG")
    png, _ = charts.build_chart("consistency", history, date(2026, 12, 8))
    assert png.startswith(b"\x89PNG")
    with pytest.raises(charts.ChartUnavailable):
        charts.build_chart("cycling", history, date(2026, 12, 8))
    with pytest.raises(charts.ChartUnavailable):
        charts.build_chart("weight", history, date(2026, 12, 8), [])
