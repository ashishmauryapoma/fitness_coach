"""Gemini client wrapper: retries, error mapping and JSON mode (SDK mocked, no network)."""
import pytest
from google.genai import errors

import ai.gemini_client as gc


class FakeResponse:
    def __init__(self, text):
        self.text = text


class FakeModels:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)
        self.configs = []

    def generate_content(self, model, contents, config):
        self.configs.append(config)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return FakeResponse(outcome)


class FakeSDK:
    def __init__(self, outcomes):
        self.models = FakeModels(outcomes)


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(gc.time, "sleep", lambda s: None)


def api_error(code):
    return errors.APIError(code, {"error": {"code": code, "message": "x", "status": "X"}})


def test_json_mode_and_retry_on_503():
    sdk = FakeSDK([api_error(503), '{"intent": "other"}'])
    client = gc.GeminiClient("k", "model-x", sdk_client=sdk)
    assert client.generate_json("sys", "prompt") == {"intent": "other"}
    assert sdk.models.configs[-1].response_mime_type == "application/json"
    assert sdk.models.configs[-1].system_instruction == "sys"


def test_non_retryable_error_raises_gemini_error():
    client = gc.GeminiClient("k", "m", sdk_client=FakeSDK([api_error(400)]))
    with pytest.raises(gc.GeminiError):
        client.generate_text("s", "p")


def test_retries_exhausted_and_empty_response():
    client = gc.GeminiClient("k", "m", max_retries=2, sdk_client=FakeSDK([api_error(429), api_error(429)]))
    with pytest.raises(gc.GeminiError):
        client.generate_text("s", "p")
    client = gc.GeminiClient("k", "m", sdk_client=FakeSDK([""]))
    with pytest.raises(gc.GeminiError):
        client.generate_text("s", "p")
