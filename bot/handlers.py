"""Telegram update router: authorization, rate limiting, state-aware dispatch and
graceful error handling. Internal errors are logged, never shown to users."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Optional

from ai.gemini_client import GeminiError
from bot import messages as msg
from bot.commands import LOG_MODE, PROFILE_EDIT, Commands, Ctx
from bot.telegram_api import TelegramError
from database.profile_repository import PROFILE_FIELDS
from database.sheets_client import StorageError
from services.workout_service import Reply
from utils.security import RateLimiter, is_authorized

logger = logging.getLogger(__name__)

MAX_TEXT_LEN = 1500
SLOW_COMMANDS = {"summary", "weekly", "monthly", "progress", "recommend", "plan", "alternative",
                 "alternatives", "report", "chart", "feeling", "log"}


class BotHandler:
    def __init__(self, container):
        self.c = container
        self.config = container.config
        self.telegram = container.telegram
        self.commands = Commands(container)
        self.limiter = RateLimiter(self.config.max_messages_per_minute, 60)
        self.unauthorized_limiter = RateLimiter(3, 3600)

    # ---- entry point ------------------------------------------------------------------------
    def handle_update(self, update: dict) -> None:
        if "callback_query" in update:
            self._guarded(update["callback_query"].get("from", {}).get("id"),
                          update["callback_query"].get("message", {}).get("chat", {}).get("id"),
                          lambda: self._handle_callback(update["callback_query"]))
        elif "message" in update:
            m = update["message"]
            self._guarded(m.get("from", {}).get("id"), m.get("chat", {}).get("id"), lambda: self._handle_message(m))
        elif "edited_message" in update:
            m = update["edited_message"]
            user_id = m.get("from", {}).get("id")
            if is_authorized(user_id, self.config.authorized_user_ids) and m.get("chat", {}).get("type") == "private":
                self._send(m["chat"]["id"], Reply(
                    "✏️ Edited messages aren't re-processed. To fix a record, send a correction like "
                    "<i>\"actually it was 4 sets\"</i> or use /undo."))

    def _guarded(self, user_id: Optional[int], chat_id: Optional[int], action) -> None:
        if user_id is None or chat_id is None:
            return
        try:
            action()
        except GeminiError:
            logger.warning("Gemini failure while handling update", extra={"user_id": user_id})
            self._safe_send(chat_id, msg.AI_UNAVAILABLE)
        except StorageError:
            logger.exception("Storage failure while handling update")
            self._safe_send(chat_id, msg.STORAGE_UNAVAILABLE)
        except TelegramError:
            logger.exception("Telegram API failure")
        except Exception:  # noqa: BLE001 - last-resort guard; never leak internals
            logger.exception("Unhandled error while handling update")
            self._safe_send(chat_id, msg.GENERIC_ERROR)

    def _safe_send(self, chat_id: int, text: str) -> None:
        try:
            self.telegram.send_message(chat_id, text)
        except Exception:  # noqa: BLE001
            logger.exception("Failed to deliver error message")

    def _send(self, chat_id: int, reply: Optional[Reply]) -> None:
        if reply is None:
            return
        self.telegram.send_message(chat_id, reply.text, reply.keyboard)
        for extra in reply.extra:
            self._send(chat_id, extra)

    def _authorize(self, user_id: int, chat: dict) -> bool:
        if chat.get("type") != "private":
            return False
        if is_authorized(user_id, self.config.authorized_user_ids):
            return True
        logger.warning("Unauthorized access attempt", extra={"user_id": user_id})
        if self.unauthorized_limiter.allow(user_id):
            self._safe_send(chat["id"], msg.UNAUTHORIZED.format(user_id=user_id))
        return False

    # ---- messages ---------------------------------------------------------------------------
    def _handle_message(self, m: dict) -> None:
        user_id, chat = m["from"]["id"], m["chat"]
        if not self._authorize(user_id, chat):
            return
        chat_id = chat["id"]
        if not self.limiter.allow(user_id):
            self._send(chat_id, Reply(msg.RATE_LIMITED))
            return
        text = (m.get("text") or "").strip()
        if not text:
            self._send(chat_id, Reply("I can read text messages only. Describe your workout in words, e.g. "
                                      "<i>\"walked 3 km in 35 minutes\"</i>."))
            return
        if len(text) > MAX_TEXT_LEN:
            self._send(chat_id, Reply(f"That message is too long (max {MAX_TEXT_LEN} characters). "
                                      "Please split it into smaller messages."))
            return
        message_id = f"{chat_id}:{m.get('message_id')}"
        sent_at = datetime.fromtimestamp(m.get("date", 0), self.config.tz) if m.get("date") else None

        if text.startswith("/"):
            self._handle_command(text, user_id, chat_id, message_id)
            return

        state = self.c.state
        edit = state.get(user_id, PROFILE_EDIT, max_age=timedelta(minutes=30))
        if edit and edit.get("field") in PROFILE_FIELDS:
            self._send(chat_id, self.commands.save_profile_value(user_id, edit["field"], text))
            return
        force = bool(state.get(user_id, LOG_MODE, max_age=timedelta(minutes=30)))
        if force:
            state.clear(user_id, LOG_MODE)
        self.telegram.send_chat_action(chat_id)
        self._send(chat_id, self.c.workout.handle_text(user_id, text, message_id, sent_at, force_log=force))

    def _handle_command(self, text: str, user_id: int, chat_id: int, message_id: str) -> None:
        head, _, args = text.partition(" ")
        name = head[1:].split("@", 1)[0].lower()
        handler = self.commands.registry.get(name)
        if handler is None:
            self._send(chat_id, Reply(f"Unknown command /{msg.h(name)}. See /help."))
            return
        if name not in {"cancel", "editprofile", "profile", "log", "help"}:
            # A command interrupts any profile-edit or /log prompt.
            self.c.state.clear_many(user_id, [PROFILE_EDIT, LOG_MODE])
        logger.info("command", extra={"user_id": user_id, "command": name})
        if name in SLOW_COMMANDS:
            self.telegram.send_chat_action(chat_id, "upload_photo" if name == "chart" else "typing")
        self._send(chat_id, handler(Ctx(user_id, chat_id, args.strip(), message_id)))

    # ---- inline buttons -----------------------------------------------------------------------
    def _handle_callback(self, q: dict) -> None:
        user_id = q["from"]["id"]
        message = q.get("message") or {}
        chat = message.get("chat") or {}
        if not self._authorize(user_id, chat):
            self.telegram.answer_callback_query(q["id"])
            return
        chat_id, data = chat["id"], q.get("data") or ""
        self.telegram.answer_callback_query(q["id"])
        if not self.limiter.allow(user_id):
            return
        kind, _, value = data.partition(":")
        w = self.c.workout
        one_shot = kind in {"undo", "dup", "fix", "rest"}
        if one_shot and message.get("message_id"):
            self.telegram.clear_inline_keyboard(chat_id, message["message_id"])

        if kind == "undo":
            reply = w.undo(user_id, value)
        elif kind == "dup":
            reply = w.confirm_duplicate(user_id, value == "save")
        elif kind == "fix":
            reply = w.confirm_correction(user_id, value == "yes")
        elif kind == "rest":
            reply = w.confirm_rest(user_id, value == "yes")
        elif kind == "pf":
            if value == "__done":
                self.c.state.clear(user_id, PROFILE_EDIT)
                reply = Reply("👍 Profile saved. View it any time with /profile.")
            elif value in PROFILE_FIELDS:
                reply = self.commands.ask_profile_value(user_id, value)
            else:
                reply = None
        elif kind == "pv":
            field, _, val = value.partition(":")
            reply = self.commands.save_profile_value(user_id, field, val) if field in PROFILE_FIELDS else None
        elif kind == "chart":
            self.telegram.send_chat_action(chat_id, "upload_photo")
            reply = self.commands.send_chart(user_id, chat_id, value)
        elif kind == "cmd" and value in {"plan", "weekly"}:
            self.telegram.send_chat_action(chat_id)
            reply = self.commands.registry[value](Ctx(user_id, chat_id, "", ""))
        else:
            reply = None
        self._send(chat_id, reply)
