"""Input validation: exercise values, profile values, configuration and security helpers."""
import base64
import json
import logging
from datetime import date

import pytest

from config import Config, ConfigError
from utils.security import RateLimiter, RedactingFilter, verify_secret
from utils.validators import (ValidationError, convert_distance, normalize_exercise, sanitize_text,
                              validate_profile_value)

TODAY = date(2026, 12, 8)


def n(**kw):
    return normalize_exercise(kw, TODAY, TODAY)


def test_rejects_non_integer_and_negative_reps():
    assert n(name="Push-ups", sets=3, reps=-5).entry is None
    assert n(name="Push-ups", sets=2.5, reps=10).entry is None


def test_sets_and_rep_list_mismatch_asks():
    result = n(name="Push-ups", sets=3, reps_per_set=[10, 8])
    assert result.entry is None and "3 sets" in result.questions[0]


def test_single_rep_value_expands_over_sets():
    entry = n(name="Push-ups", sets=3, reps_per_set=[12]).entry
    assert entry.reps_per_set == [12, 12, 12]


@pytest.mark.parametrize("kw", [
    dict(name="Push-ups", sets=50, reps=10),
    dict(name="Dumbbell Curls", sets=3, reps=10, weight=900, weight_unit="kg"),
    dict(name="Walking", distance=500, distance_unit="km"),
    dict(name="Walking", duration=2000, duration_unit="min"),
    dict(name="Running", distance=10, distance_unit="km", duration=10, duration_unit="min"),  # 60 km/h
    dict(name="Walking", distance=10, distance_unit="km", duration=30, duration_unit="min"),  # 20 km/h walk
])
def test_implausible_values_need_confirmation(kw):
    assert n(**kw).entry is None


def test_unknown_units_rejected():
    assert n(name="Running", distance=5, distance_unit="parsecs").entry is None
    with pytest.raises(ValidationError):
        convert_distance(5, None)


def test_weight_without_unit_assumes_kg_and_says_so():
    entry = n(name="Dumbbell Curls", sets=3, reps=12, weight=5).entry
    assert entry.weight_kg == 5 and "weight unit assumed kg" in entry.assumptions


def test_unknown_exercise_accepted_with_measurement():
    entry = n(name="battle ropes", category="Full Body", duration=5, duration_unit="min").entry
    assert entry.name == "Battle Ropes" and entry.category == "Full Body"
    assert n(name="battle ropes", category="nonsense").entry is None


def test_sanitize_text_blocks_formula_and_control_chars():
    assert sanitize_text("=HYPERLINK(\"x\")").startswith("'=")
    assert sanitize_text("a\x00b\n  c") == "ab c"
    assert len(sanitize_text("x" * 1000)) == 300


@pytest.mark.parametrize("field,raw,expected", [
    ("age", "19", "19"), ("height_cm", "5'9\"", "175.3"), ("height_cm", "172 cm", "172"),
    ("weight_kg", "150 lb", "68.04"), ("weight_kg", "64", "64"), ("experience", "Beginner", "beginner"),
    ("workout_days_per_week", "4", "4"), ("workout_duration_minutes", "45 min", "45"),
    ("daily_report", "OFF", "off"), ("limitations", "none", "None"),
])
def test_profile_values(field, raw, expected):
    assert validate_profile_value(field, raw) == expected


@pytest.mark.parametrize("field,raw", [
    ("age", "5"), ("age", "abc"), ("height_cm", "20"), ("weight_kg", "1000"), ("experience", "pro"),
    ("workout_days_per_week", "9"), ("daily_report", "maybe"), ("goals", "   "),
])
def test_profile_invalid_values(field, raw):
    with pytest.raises(ValidationError):
        validate_profile_value(field, raw)


BASE_ENV = {
    "TELEGRAM_BOT_TOKEN": "123:abc", "TELEGRAM_WEBHOOK_SECRET": "good_secret-1", "GEMINI_API_KEY": "k",
    "GEMINI_MODEL": "some-model", "STORAGE_BACKEND": "memory", "AUTHORIZED_USER_IDS": "1, 2",
}


def test_config_loads_and_hides_secrets():
    cfg = Config.from_env(BASE_ENV)
    assert cfg.authorized_user_ids == frozenset({1, 2}) and cfg.timezone == "Asia/Kolkata"
    assert cfg.daily_report_time.hour == 21
    assert "123:abc" not in repr(cfg) and "good_secret" not in repr(cfg)


@pytest.mark.parametrize("override", [
    {"TELEGRAM_BOT_TOKEN": ""}, {"GEMINI_MODEL": ""}, {"TELEGRAM_WEBHOOK_SECRET": "has spaces!"},
    {"TIMEZONE": "Mars/Base"}, {"DAILY_REPORT_TIME": "25:00"}, {"AUTHORIZED_USER_IDS": "abc"},
    {"STORAGE_BACKEND": "sheets"}, {"PUBLIC_URL": "http://insecure.example"},
])
def test_config_errors(override):
    with pytest.raises(ConfigError):
        Config.from_env({**BASE_ENV, **override})


def test_service_account_json_and_base64():
    sa = {"client_email": "bot@x.iam.gserviceaccount.com", "private_key": "k", "token_uri": "https://t"}
    env = {**BASE_ENV, "STORAGE_BACKEND": "sheets"}
    assert Config.from_env({**env, "GOOGLE_SERVICE_ACCOUNT_JSON": json.dumps(sa)}).google_service_account_info == sa
    b64 = base64.b64encode(json.dumps(sa).encode()).decode()
    assert Config.from_env({**env, "GOOGLE_SERVICE_ACCOUNT_JSON": b64}).google_service_account_info == sa
    with pytest.raises(ConfigError):
        Config.from_env({**env, "GOOGLE_SERVICE_ACCOUNT_JSON": json.dumps({"client_email": "x"})})


def test_security_helpers():
    assert verify_secret("abc", "abc") and not verify_secret("abd", "abc") and not verify_secret(None, "abc")
    limiter = RateLimiter(2, 60)
    assert limiter.allow(1, 0) and limiter.allow(1, 1) and not limiter.allow(1, 2) and limiter.allow(1, 61)


def test_log_redaction():
    record = logging.LogRecord("x", logging.ERROR, __file__, 1,
                               "POST https://api.telegram.org/bot123456:ABCDEFGHIJKLMNOPQRSTUVWX/send key=%s",
                               ("supersecretkey",), None)
    RedactingFilter(["supersecretkey"]).filter(record)
    text = record.getMessage()
    assert "ABCDEFGHIJ" not in text and "supersecretkey" not in text
