"""Thin wrapper around the official Google Gen AI SDK (`google-genai`).

The model id comes from GEMINI_MODEL so it can be updated without code changes.
Handles retries for rate limits / transient server errors and robust JSON parsing.
"""
from __future__ import annotations

import json
import logging
import random
import re
import time
from typing import Any, Optional

logger = logging.getLogger(__name__)


class GeminiError(Exception):
    """Any failure talking to Gemini. Messages are safe to log but are never shown to users."""


class GeminiClient:
    RETRYABLE = {408, 429, 500, 502, 503, 504}

    def __init__(self, api_key: str, model: str, timeout_seconds: int = 60, max_retries: int = 3, sdk_client=None):
        self.model = model
        self.max_retries = max_retries
        if sdk_client is not None:
            self._client = sdk_client
        else:
            from google import genai
            from google.genai import types

            self._client = genai.Client(api_key=api_key,
                                        http_options=types.HttpOptions(timeout=timeout_seconds * 1000))

    def _config(self, system: str, temperature: float, json_mode: bool, max_tokens: Optional[int]):
        from google.genai import types

        kwargs: dict[str, Any] = {"system_instruction": system, "temperature": temperature}
        if json_mode:
            kwargs["response_mime_type"] = "application/json"
        if max_tokens:
            kwargs["max_output_tokens"] = max_tokens
        return types.GenerateContentConfig(**kwargs)

    def _generate(self, system: str, prompt: str, temperature: float, json_mode: bool,
                  max_tokens: Optional[int] = None) -> str:
        from google.genai import errors

        delay = 2.0
        last_exc: Optional[Exception] = None
        for attempt in range(1, self.max_retries + 1):
            try:
                response = self._client.models.generate_content(
                    model=self.model, contents=prompt,
                    config=self._config(system, temperature, json_mode, max_tokens))
                text = getattr(response, "text", None)
                if not text:
                    raise GeminiError("Gemini returned an empty response (possibly blocked or truncated)")
                return text
            except errors.APIError as exc:
                last_exc = exc
                code = getattr(exc, "code", None)
                if code not in self.RETRYABLE or attempt == self.max_retries:
                    logger.error("Gemini API error %s on attempt %d", code, attempt)
                    raise GeminiError(f"Gemini API error {code}") from exc
                logger.warning("Gemini API error %s (attempt %d), retrying", code, attempt)
            except GeminiError:
                raise
            except Exception as exc:  # network timeouts from httpx etc.
                last_exc = exc
                if attempt == self.max_retries:
                    logger.error("Gemini request failed: %s", type(exc).__name__)
                    raise GeminiError("Gemini request failed") from exc
                logger.warning("Gemini request error %s (attempt %d), retrying", type(exc).__name__, attempt)
            time.sleep(delay + random.uniform(0, 1))
            delay *= 2
        raise GeminiError("Gemini request failed") from last_exc

    def generate_text(self, system: str, prompt: str, temperature: float = 0.5,
                      max_tokens: Optional[int] = None) -> str:
        return self._generate(system, prompt, temperature, json_mode=False, max_tokens=max_tokens).strip()

    def generate_json(self, system: str, prompt: str, temperature: float = 0.0) -> dict:
        text = self._generate(system, prompt, temperature, json_mode=True)
        return parse_json_response(text)


def parse_json_response(text: str) -> dict:
    """Parse a JSON object from model output, tolerating code fences and stray prose."""
    cleaned = text.strip()
    fence = re.match(r"^```(?:json)?\s*(.*?)\s*```$", cleaned, re.S)
    if fence:
        cleaned = fence.group(1)
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        start, end = cleaned.find("{"), cleaned.rfind("}")
        if start == -1 or end <= start:
            raise GeminiError("Gemini response was not valid JSON")
        try:
            data = json.loads(cleaned[start:end + 1])
        except json.JSONDecodeError as exc:
            raise GeminiError("Gemini response was not valid JSON") from exc
    if not isinstance(data, dict):
        raise GeminiError("Gemini JSON response was not an object")
    return data
