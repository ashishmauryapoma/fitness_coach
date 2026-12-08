"""Minimal synchronous Telegram Bot API client (requests-based).

Handles 429 retry_after, transient 5xx/network retries, HTML fallback and
message splitting. The bot token is never logged (the URL contains it, so
errors are re-raised without the URL).
"""
from __future__ import annotations

import json
import logging
import re
import time
from typing import Any, Optional

import requests

logger = logging.getLogger(__name__)

MAX_MESSAGE_LEN = 4096
MAX_CAPTION_LEN = 1024


class TelegramError(Exception):
    def __init__(self, description: str, code: Optional[int] = None):
        super().__init__(description)
        self.code = code


def split_message(text: str, limit: int = MAX_MESSAGE_LEN) -> list[str]:
    if len(text) <= limit:
        return [text]
    parts, current = [], ""
    for line in text.split("\n"):
        while len(line) > limit:
            if current:
                parts.append(current)
                current = ""
            parts.append(line[:limit])
            line = line[limit:]
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > limit:
            parts.append(current)
            current = line
        else:
            current = candidate
    if current:
        parts.append(current)
    return parts


def strip_html(text: str) -> str:
    text = re.sub(r"<[^>]+>", "", text)
    return text.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"').replace("&amp;", "&")


class TelegramAPI:
    def __init__(self, token: str, timeout: float = 20.0, max_retries: int = 3, session: Optional[requests.Session] = None):
        self._base = f"https://api.telegram.org/bot{token}/"
        self.timeout = timeout
        self.max_retries = max_retries
        self.session = session or requests.Session()

    def call(self, method: str, data: Optional[dict] = None, files: Optional[dict] = None) -> Any:
        for attempt in range(1, self.max_retries + 1):
            try:
                if files:
                    resp = self.session.post(self._base + method, data=data, files=files, timeout=self.timeout)
                else:
                    resp = self.session.post(self._base + method, json=data or {}, timeout=self.timeout)
            except (requests.ConnectionError, requests.Timeout):
                logger.warning("Telegram %s network error (attempt %d)", method, attempt)
                if attempt == self.max_retries:
                    raise TelegramError(f"{method}: network error") from None
                time.sleep(attempt)
                continue
            try:
                body = resp.json()
            except ValueError:
                body = {"ok": False, "description": f"HTTP {resp.status_code}"}
            if body.get("ok"):
                return body.get("result")
            code = body.get("error_code", resp.status_code)
            desc = body.get("description", "unknown error")
            if code == 429 and attempt < self.max_retries:
                wait = min(int(body.get("parameters", {}).get("retry_after", 1)), 30)
                logger.warning("Telegram rate limit on %s, waiting %ss", method, wait)
                time.sleep(wait)
                continue
            if code >= 500 and attempt < self.max_retries:
                time.sleep(attempt)
                continue
            raise TelegramError(f"{method}: {desc}", code)
        raise TelegramError(f"{method}: failed after retries")

    # ---- convenience wrappers ----------------------------------------------------
    def send_message(self, chat_id: int, text: str, reply_markup: Optional[dict] = None,
                     parse_mode: Optional[str] = "HTML") -> None:
        chunks = split_message(text)
        for i, chunk in enumerate(chunks):
            payload: dict[str, Any] = {"chat_id": chat_id, "text": chunk, "disable_web_page_preview": True}
            if parse_mode:
                payload["parse_mode"] = parse_mode
            if reply_markup and i == len(chunks) - 1:
                payload["reply_markup"] = reply_markup
            try:
                self.call("sendMessage", payload)
            except TelegramError as exc:
                if exc.code == 400 and parse_mode and "parse" in str(exc).lower():
                    payload.pop("parse_mode", None)
                    payload["text"] = strip_html(chunk)
                    self.call("sendMessage", payload)
                else:
                    raise

    def send_photo(self, chat_id: int, png: bytes, caption: str = "") -> None:
        data = {"chat_id": str(chat_id), "caption": caption[:MAX_CAPTION_LEN], "parse_mode": "HTML"}
        self.call("sendPhoto", data=data, files={"photo": ("chart.png", png, "image/png")})

    def send_chat_action(self, chat_id: int, action: str = "typing") -> None:
        try:
            self.call("sendChatAction", {"chat_id": chat_id, "action": action})
        except TelegramError:
            pass  # cosmetic

    def answer_callback_query(self, callback_id: str, text: str = "") -> None:
        try:
            self.call("answerCallbackQuery", {"callback_query_id": callback_id, "text": text[:190]})
        except TelegramError:
            pass

    def clear_inline_keyboard(self, chat_id: int, message_id: int) -> None:
        try:
            self.call("editMessageReplyMarkup", {"chat_id": chat_id, "message_id": message_id,
                                                  "reply_markup": {"inline_keyboard": []}})
        except TelegramError:
            pass

    def set_webhook(self, url: str, secret_token: str) -> Any:
        return self.call("setWebhook", {
            "url": url, "secret_token": secret_token, "max_connections": 10,
            "allowed_updates": ["message", "edited_message", "callback_query"],
        })

    def delete_webhook(self) -> Any:
        return self.call("deleteWebhook", {"drop_pending_updates": False})

    def get_webhook_info(self) -> dict:
        return self.call("getWebhookInfo")

    def get_me(self) -> dict:
        return self.call("getMe")

    def set_my_commands(self, commands: list[tuple[str, str]]) -> Any:
        return self.call("setMyCommands", {"commands": json.loads(json.dumps(
            [{"command": c, "description": d[:256]} for c, d in commands]))})
