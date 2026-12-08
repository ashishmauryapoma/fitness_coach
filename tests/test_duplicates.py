"""Duplicate prevention: webhook updates, repeated messages and identical workouts."""
from database.schema import EXERCISE_LOGS
from database.state_repository import UpdateDeduplicator
from tests.conftest import USER_ID, callback_update, ex, message_update, parsed

PUSHUPS = parsed(ex("Push-ups", "Chest", sets=3, reps=15))


def test_update_claimed_once_and_survives_restart(backend, config):
    d1 = UpdateDeduplicator(backend, config.tz)
    assert d1.claim(1001) is True
    assert d1.claim(1001) is False
    # a fresh instance (e.g. after a restart) still sees the persisted claim
    d2 = UpdateDeduplicator(backend, config.tz)
    assert d2.claim(1001) is False and d2.claim(1002) is True


def test_same_message_not_logged_twice(container, gemini, telegram):
    gemini.queue(PUSHUPS, PUSHUPS)
    container.handler.handle_update(message_update(1, "3 sets of 15 pushups", message_id=50))
    container.handler.handle_update(message_update(2, "3 sets of 15 pushups", message_id=50))
    rows = container.backend.get_rows(EXERCISE_LOGS)
    assert len(rows) == 1 and "already recorded" in telegram.last


def test_identical_workout_asks_for_confirmation(container, gemini, telegram):
    gemini.queue(PUSHUPS, PUSHUPS)
    container.handler.handle_update(message_update(1, "3 sets of 15 pushups"))
    container.handler.handle_update(message_update(2, "3x15 pushups"))
    assert len(container.backend.get_rows(EXERCISE_LOGS)) == 1
    assert "looks identical" in telegram.last
    assert telegram.messages[-1]["markup"]["inline_keyboard"][0][0]["callback_data"] == "dup:save"

    container.handler.handle_update(callback_update(3, "dup:skip"))
    assert len(container.backend.get_rows(EXERCISE_LOGS)) == 1


def test_confirmed_duplicate_is_saved(container, gemini, telegram):
    gemini.queue(PUSHUPS, PUSHUPS)
    container.handler.handle_update(message_update(1, "3 sets of 15 pushups"))
    container.handler.handle_update(message_update(2, "another 3 sets of 15 pushups"))
    container.handler.handle_update(callback_update(3, "dup:save"))
    assert len(container.backend.get_rows(EXERCISE_LOGS)) == 2
    # the confirmation token is single-use
    container.handler.handle_update(callback_update(4, "dup:save"))
    assert len(container.backend.get_rows(EXERCISE_LOGS)) == 2 and "expired" in telegram.last


def test_different_workout_is_not_a_duplicate(container, gemini):
    gemini.queue(PUSHUPS, parsed(ex("Push-ups", "Chest", sets=3, reps=16)))
    container.handler.handle_update(message_update(1, "3 sets of 15 pushups"))
    container.handler.handle_update(message_update(2, "3 sets of 16 pushups"))
    assert len(container.backend.get_rows(EXERCISE_LOGS)) == 2


def test_duplicate_window_zero_disables_check(container, gemini):
    container.workout.duplicate_window = 0
    gemini.queue(PUSHUPS, PUSHUPS)
    container.handler.handle_update(message_update(1, "a"))
    container.handler.handle_update(message_update(2, "b"))
    assert len(container.exercises.list(USER_ID)) == 2
