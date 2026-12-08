"""Authorization, secret comparison, rate limiting and log redaction."""
from __future__ import annotations

import hmac
import logging
import re
import threading
import time
from collections import defaultdict, deque
from typing import Iterable


def is_authorized(user_id: int | None, allowed: Iterable[int]) -> bool:
    return user_id is not None and user_id in set(allowed)


def verify_secret(provided: str | None, expected: str) -> bool:
    if not expected or not provided:
        return False
    return hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))


def mask(secret: str, visible: int = 4) -> str:
    if not secret:
        return ""
    return "*" * max(len(secret) - visible, 4) + secret[-visible:]


class RateLimiter:
    """Sliding-window per-key limiter. Abuse protection only, so in-memory is fine."""

    def __init__(self, max_events: int, window_seconds: float = 60.0):
        self.max_events = max_events
        self.window = window_seconds
        self._events: dict[object, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: object, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        with self._lock:
            events = self._events[key]
            while events and now - events[0] > self.window:
                events.popleft()
            if len(events) >= self.max_events:
                return False
            events.append(now)
            return True


class RedactingFilter(logging.Filter):
    """Removes secrets (bot token, API keys) from every log record."""

    _GENERIC = [
        re.compile(r"bot\d{5,}:[A-Za-z0-9_-]{20,}"),        # Telegram token inside URLs
        re.compile(r"AIza[0-9A-Za-z_-]{20,}"),              # Google API keys
        re.compile(r"-----BEGIN PRIVATE KEY-----.*?-----END PRIVATE KEY-----", re.S),
    ]

    def __init__(self, secrets: Iterable[str] = ()):
        super().__init__()
        self._secrets = [s for s in secrets if s and len(s) >= 6]

    def _redact(self, text: str) -> str:
        for secret in self._secrets:
            text = text.replace(secret, "[REDACTED]")
        for pattern in self._GENERIC:
            text = pattern.sub("[REDACTED]", text)
        return text

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # noqa: BLE001
            return True
        redacted = self._redact(message)
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = self._redact(record.exc_text)
        if redacted != message or record.args:
            record.msg, record.args = redacted, None
        return True
