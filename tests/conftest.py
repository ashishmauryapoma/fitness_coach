"""Shared fixtures. All external services (Gemini, Telegram, Google Sheets) are faked."""
from __future__ import annotations

import os
import sys
from datetime import date, datetime, time
from pathlib import Path

import pytest

os.environ["FITNESS_COACH_SKIP_APP_INIT"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from ai.gemini_client import GeminiError  # noqa: E402
from config import Config  # noqa: E402
from container import build_container  # noqa: E402
from database.sheets_client import InMemoryBackend  # noqa: E402

USER_ID = 111
CHAT_ID = 111


class FakeGemini:
    model = "fake-model"

    def __init__(self):
        self.json_responses: list = []
        self.text_response = "Solid, consistent work this period."
        self.fail = False
        self.calls: list[tuple[str, str]] = []

    def queue(self, *responses):
        self.json_responses.extend(responses)

    def generate_json(self, system, prompt, temperature=0.0):
        self.calls.append(("json", prompt))
        if self.fail:
            raise GeminiError("simulated outage")
        if not self.json_responses:
            raise AssertionError("FakeGemini: no JSON response queued")
        nxt = self.json_responses.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt(prompt) if callable(nxt) else nxt

    def generate_text(self, system, prompt, temperature=0.5, max_tokens=None):
        self.calls.append(("text", prompt))
        if self.fail:
            raise GeminiError("simulated outage")
        return self.text_response


class FakeTelegram:
    def __init__(self):
        self.messages: list[dict] = []
        self.photos: list[dict] = []
        self.callbacks_answered = 0

    def send_message(self, chat_id, text, reply_markup=None, parse_mode="HTML"):
        self.messages.append({"chat_id": chat_id, "text": text, "markup": reply_markup})

    def send_photo(self, chat_id, png, caption=""):
        self.photos.append({"chat_id": chat_id, "png": png, "caption": caption})

    def send_chat_action(self, chat_id, action="typing"):
        pass

    def answer_callback_query(self, callback_id, text=""):
        self.callbacks_answered += 1

    def clear_inline_keyboard(self, chat_id, message_id):
        pass

    def set_webhook(self, url, secret_token):
        return True

    def set_my_commands(self, commands):
        return True

    @property
    def last(self) -> str:
        return self.messages[-1]["text"] if self.messages else ""

    def all_text(self) -> str:
        return "\n---\n".join(m["text"] for m in self.messages)


def make_config(**overrides) -> Config:
    params = dict(
        telegram_bot_token="123456:TEST_TOKEN_abcdefghijklmnopqrstuv",
        telegram_webhook_secret="webhook_secret_123",
        gemini_api_key="test-gemini-key",
        gemini_model="fake-model",
        storage_backend="memory",
        authorized_user_ids=frozenset({USER_ID}),
        enable_scheduler=False,
        auto_set_webhook=False,
        cron_secret="cron_secret_123",
        daily_report_time=time(21, 0),
        duplicate_window_minutes=30,
    )
    params.update(overrides)
    return Config(**params)


@pytest.fixture
def config():
    return make_config()


@pytest.fixture
def gemini():
    return FakeGemini()


@pytest.fixture
def telegram():
    return FakeTelegram()


@pytest.fixture
def backend():
    b = InMemoryBackend()
    b.ensure_schema()
    return b


@pytest.fixture
def container(config, backend, gemini, telegram):
    c = build_container(config, backend=backend, gemini=gemini, telegram=telegram)
    c.ensure_ready()
    return c


# ---- helpers for building parser outputs and records ------------------------------------
def ex(name, category="Other", **kw):
    base = {"name": name, "category": category, "sets": None, "reps": None, "reps_per_set": None,
            "weight": None, "weight_unit": None, "distance": None, "distance_unit": None,
            "duration": None, "duration_unit": None, "date": None, "notes": None}
    base.update(kw)
    return base


def parsed(*exercises, intent="log_exercise", **kw):
    out = {"intent": intent, "date": None, "exercises": list(exercises), "correction": None, "wellness": None,
           "clarification_needed": False, "clarification_question": None}
    out.update(kw)
    return out


def record(name, d: date, category=None, **kw):
    from utils import exercise_catalog as catalog

    info = catalog.lookup(name)
    r = {"log_id": kw.pop("log_id", f"EX-{d:%Y%m%d}-{name[:3]}{len(kw)}"), "user_id": USER_ID, "date": d,
         "timestamp": f"{d.isoformat()}T18:00:00", "name": catalog.canonical_name(name),
         "category": category or (info.category if info else "Other"), "sets": None, "reps_per_set": None,
         "total_reps": None, "weight_kg": None, "distance_km": None, "duration_minutes": None, "notes": "",
         "source": "test", "created_at": datetime(d.year, d.month, d.day, 18), "status": "active",
         "corrects": "", "fingerprint": "", "message_id": "", "batch_id": ""}
    r.update(kw)
    if r["reps_per_set"] and r["total_reps"] is None:
        r["total_reps"] = sum(r["reps_per_set"])
        r["sets"] = r["sets"] or len(r["reps_per_set"])
    return r


def message_update(update_id, text, user_id=USER_ID, message_id=None):
    return {"update_id": update_id, "message": {
        "message_id": message_id or update_id, "date": int(datetime.now().timestamp()),
        "from": {"id": user_id, "is_bot": False, "first_name": "T"},
        "chat": {"id": user_id, "type": "private"}, "text": text}}


def callback_update(update_id, data, user_id=USER_ID):
    return {"update_id": update_id, "callback_query": {
        "id": f"cb{update_id}", "from": {"id": user_id}, "data": data,
        "message": {"message_id": 999, "chat": {"id": user_id, "type": "private"}}}}
