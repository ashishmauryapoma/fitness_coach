"""Environment-based configuration for AI Fitness Coach.

All secrets come from environment variables (or a Render secret file). Nothing
sensitive is ever hardcoded, logged or exposed through the health endpoints.
"""
from __future__ import annotations

import base64
import json
import os
import re
from dataclasses import dataclass, field
from datetime import time
from typing import Mapping, Optional
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


class ConfigError(Exception):
    """Raised when required configuration is missing or invalid."""


_SECRET_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{1,256}$")


def _get(env: Mapping[str, str], name: str, default: str = "") -> str:
    value = env.get(name, default)
    return value.strip() if isinstance(value, str) else default


def _get_bool(env: Mapping[str, str], name: str, default: bool) -> bool:
    raw = _get(env, name)
    if not raw:
        return default
    if raw.lower() in {"1", "true", "yes", "on"}:
        return True
    if raw.lower() in {"0", "false", "no", "off"}:
        return False
    raise ConfigError(f"{name} must be true/false, got {raw!r}")


def _get_int(env: Mapping[str, str], name: str, default: int, lo: int, hi: int) -> int:
    raw = _get(env, name)
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be an integer") from exc
    if not lo <= value <= hi:
        raise ConfigError(f"{name} must be between {lo} and {hi}")
    return value


def _parse_time(raw: str) -> time:
    match = re.fullmatch(r"(\d{1,2}):(\d{2})", raw)
    if not match:
        raise ConfigError("DAILY_REPORT_TIME must be HH:MM (24-hour), e.g. 21:00")
    hour, minute = int(match.group(1)), int(match.group(2))
    if hour > 23 or minute > 59:
        raise ConfigError("DAILY_REPORT_TIME must be a valid 24-hour time")
    return time(hour, minute)


def _parse_user_ids(raw: str) -> frozenset[int]:
    ids: set[int] = set()
    for part in re.split(r"[,\s]+", raw):
        if not part:
            continue
        if not re.fullmatch(r"-?\d+", part):
            raise ConfigError("AUTHORIZED_USER_IDS must be comma-separated numeric Telegram user IDs")
        ids.add(int(part))
    return frozenset(ids)


def load_service_account_info(env: Mapping[str, str]) -> Optional[dict]:
    """Load service-account credentials from env.

    Accepts, in order of preference:
      * GOOGLE_SERVICE_ACCOUNT_JSON containing raw JSON,
      * GOOGLE_SERVICE_ACCOUNT_JSON containing base64-encoded JSON,
      * GOOGLE_SERVICE_ACCOUNT_FILE pointing to a JSON file (e.g. a Render secret file).
    """
    raw = _get(env, "GOOGLE_SERVICE_ACCOUNT_JSON")
    path = _get(env, "GOOGLE_SERVICE_ACCOUNT_FILE")
    text: Optional[str] = None
    if raw:
        if raw.lstrip().startswith("{"):
            text = raw
        else:
            try:
                text = base64.b64decode(raw, validate=True).decode("utf-8")
            except Exception as exc:  # noqa: BLE001 - re-raised as config error
                raise ConfigError("GOOGLE_SERVICE_ACCOUNT_JSON is neither JSON nor base64-encoded JSON") from exc
    elif path:
        try:
            with open(path, "r", encoding="utf-8") as handle:
                text = handle.read()
        except OSError as exc:
            raise ConfigError("GOOGLE_SERVICE_ACCOUNT_FILE could not be read") from exc
    if text is None:
        return None
    try:
        info = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ConfigError("Service-account credentials are not valid JSON") from exc
    for key in ("client_email", "private_key", "token_uri"):
        if key not in info:
            raise ConfigError(f"Service-account JSON is missing '{key}'")
    return info


@dataclass(frozen=True)
class Config:
    telegram_bot_token: str = field(repr=False)
    telegram_webhook_secret: str = field(repr=False)
    gemini_api_key: str = field(repr=False)
    gemini_model: str
    google_sheets_id: str = ""
    google_service_account_info: Optional[dict] = field(default=None, repr=False)
    spreadsheet_title: str = "AI Fitness Coach"
    share_spreadsheet_with: str = ""
    timezone: str = "Asia/Kolkata"
    daily_report_time: time = time(21, 0)
    daily_report_enabled: bool = True
    enable_scheduler: bool = True
    authorized_user_ids: frozenset = frozenset()
    public_url: str = ""
    auto_set_webhook: bool = True
    cron_secret: str = field(default="", repr=False)
    storage_backend: str = "sheets"
    duplicate_window_minutes: int = 30
    gemini_timeout_seconds: int = 60
    max_messages_per_minute: int = 20
    max_log_age_days: int = 365
    log_level: str = "INFO"
    log_json: bool = False

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    @property
    def webhook_url(self) -> str:
        return f"{self.public_url.rstrip('/')}/webhook" if self.public_url else ""

    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None) -> "Config":
        env = os.environ if env is None else env
        errors: list[str] = []

        token = _get(env, "TELEGRAM_BOT_TOKEN")
        if not token:
            errors.append("TELEGRAM_BOT_TOKEN is required")

        secret = _get(env, "TELEGRAM_WEBHOOK_SECRET")
        if not secret:
            errors.append("TELEGRAM_WEBHOOK_SECRET is required (letters, digits, _ and -, up to 256 chars)")
        elif not _SECRET_TOKEN_RE.fullmatch(secret):
            errors.append("TELEGRAM_WEBHOOK_SECRET may only contain A-Z, a-z, 0-9, _ and - (1-256 chars)")

        gemini_key = _get(env, "GEMINI_API_KEY")
        if not gemini_key:
            errors.append("GEMINI_API_KEY is required")
        gemini_model = _get(env, "GEMINI_MODEL")
        if not gemini_model:
            errors.append("GEMINI_MODEL is required (set it to a currently supported Gemini model id)")

        storage = (_get(env, "STORAGE_BACKEND") or "sheets").lower()
        if storage not in {"sheets", "memory"}:
            errors.append("STORAGE_BACKEND must be 'sheets' or 'memory'")

        sa_info = None
        try:
            sa_info = load_service_account_info(env)
        except ConfigError as exc:
            errors.append(str(exc))
        if storage == "sheets" and sa_info is None and not errors:
            errors.append("GOOGLE_SERVICE_ACCOUNT_JSON (or GOOGLE_SERVICE_ACCOUNT_FILE) is required for Google Sheets storage")

        tz_name = _get(env, "TIMEZONE") or "Asia/Kolkata"
        try:
            ZoneInfo(tz_name)
        except (ZoneInfoNotFoundError, ValueError):
            errors.append(f"TIMEZONE {tz_name!r} is not a valid IANA timezone")

        try:
            report_time = _parse_time(_get(env, "DAILY_REPORT_TIME") or "21:00")
        except ConfigError as exc:
            errors.append(str(exc))
            report_time = time(21, 0)

        try:
            user_ids = _parse_user_ids(_get(env, "AUTHORIZED_USER_IDS"))
        except ConfigError as exc:
            errors.append(str(exc))
            user_ids = frozenset()

        public_url = _get(env, "PUBLIC_URL") or _get(env, "RENDER_EXTERNAL_URL")
        if public_url and not public_url.startswith("https://"):
            errors.append("PUBLIC_URL must start with https:// (Telegram requires HTTPS webhooks)")

        try:
            cfg = cls(
                telegram_bot_token=token,
                telegram_webhook_secret=secret,
                gemini_api_key=gemini_key,
                gemini_model=gemini_model,
                google_sheets_id=_get(env, "GOOGLE_SHEETS_ID"),
                google_service_account_info=sa_info,
                spreadsheet_title=_get(env, "SPREADSHEET_TITLE") or "AI Fitness Coach",
                share_spreadsheet_with=_get(env, "SHARE_SPREADSHEET_WITH"),
                timezone=tz_name,
                daily_report_time=report_time,
                daily_report_enabled=_get_bool(env, "DAILY_REPORT_ENABLED", True),
                enable_scheduler=_get_bool(env, "ENABLE_SCHEDULER", True),
                authorized_user_ids=user_ids,
                public_url=public_url,
                auto_set_webhook=_get_bool(env, "AUTO_SET_WEBHOOK", True),
                cron_secret=_get(env, "CRON_SECRET"),
                storage_backend=storage,
                duplicate_window_minutes=_get_int(env, "DUPLICATE_WINDOW_MINUTES", 30, 0, 1440),
                gemini_timeout_seconds=_get_int(env, "GEMINI_TIMEOUT_SECONDS", 60, 5, 300),
                max_messages_per_minute=_get_int(env, "MAX_MESSAGES_PER_MINUTE", 20, 1, 600),
                max_log_age_days=_get_int(env, "MAX_LOG_AGE_DAYS", 365, 1, 3650),
                log_level=(_get(env, "LOG_LEVEL") or "INFO").upper(),
                log_json=_get_bool(env, "LOG_JSON", False),
            )
        except ConfigError as exc:
            errors.append(str(exc))
            cfg = None  # type: ignore[assignment]

        if errors:
            raise ConfigError("Invalid configuration:\n  - " + "\n  - ".join(errors))
        return cfg
