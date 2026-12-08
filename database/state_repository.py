"""Persistent conversation state and webhook update de-duplication, both in Sheets.

Nothing critical lives only in process memory: pending clarifications,
confirmations, profile-edit flows and "report sent" flags survive restarts.
"""
from __future__ import annotations

import json
import logging
import threading
from collections import OrderedDict
from datetime import datetime, timedelta
from typing import Any, Optional
from zoneinfo import ZoneInfo

from database.exercise_repository import as_int
from database.schema import BOT_STATE, PROCESSED_UPDATES
from utils.date_utils import parse_iso_datetime

logger = logging.getLogger(__name__)


class StateRepository:
    def __init__(self, backend, tz: ZoneInfo):
        self.backend = backend
        self.tz = tz
        self._lock = threading.RLock()

    def _find(self, user_id: int, key: str) -> Optional[dict]:
        for row in self.backend.get_rows(BOT_STATE):
            if as_int(row.get("User_ID")) == user_id and row.get("State_Key") == key:
                return row
        return None

    def get(self, user_id: int, key: str, max_age: Optional[timedelta] = None) -> Any:
        row = self._find(user_id, key)
        if not row or row.get("Value_JSON") in (None, ""):
            return None
        if max_age is not None:
            updated = parse_iso_datetime(row.get("Updated_At"))
            if updated is None or datetime.now(self.tz) - updated > max_age:
                return None
        try:
            return json.loads(row["Value_JSON"])
        except (TypeError, json.JSONDecodeError):
            logger.warning("Corrupt state value for key %s", key)
            return None

    def set(self, user_id: int, key: str, value: Any) -> None:
        payload = {
            "User_ID": user_id, "State_Key": key,
            "Value_JSON": "" if value is None else json.dumps(value, ensure_ascii=False, default=str),
            "Updated_At": datetime.now(self.tz).isoformat(timespec="seconds"),
        }
        with self._lock:
            row = self._find(user_id, key)
            if row:
                self.backend.update_row_fields(BOT_STATE, row["_row"],
                                               {"Value_JSON": payload["Value_JSON"], "Updated_At": payload["Updated_At"]})
            else:
                self.backend.append_rows(BOT_STATE, [payload])

    def clear(self, user_id: int, key: str) -> None:
        if self._find(user_id, key):
            self.set(user_id, key, None)

    def clear_many(self, user_id: int, keys: list[str]) -> None:
        for key in keys:
            self.clear(user_id, key)


class UpdateDeduplicator:
    """Claims Telegram update_ids so retried webhook deliveries are processed once.

    Run gunicorn with a single worker (see Procfile/render.yaml): the in-process
    lock plus the persistent Processed_Updates sheet then gives exactly-once claims
    across retries and restarts.
    """

    def __init__(self, backend, tz: ZoneInfo, memory_size: int = 2000, retention_days: int = 3):
        self.backend = backend
        self.tz = tz
        self.retention = timedelta(days=retention_days)
        self._recent: "OrderedDict[int, None]" = OrderedDict()
        self._memory_size = memory_size
        self._lock = threading.Lock()
        self._claims_since_prune = 0

    def claim(self, update_id: int) -> bool:
        with self._lock:
            if update_id in self._recent:
                return False
            for row in self.backend.get_rows(PROCESSED_UPDATES):
                if as_int(row.get("Update_ID")) == update_id:
                    self._remember(update_id)
                    return False
            self.backend.append_rows(PROCESSED_UPDATES, [{
                "Update_ID": update_id, "Received_At": datetime.now(self.tz).isoformat(timespec="seconds")}])
            self._remember(update_id)
            self._claims_since_prune += 1
        if self._claims_since_prune >= 200:
            self.prune()
        return True

    def _remember(self, update_id: int) -> None:
        self._recent[update_id] = None
        while len(self._recent) > self._memory_size:
            self._recent.popitem(last=False)

    def prune(self) -> int:
        cutoff = datetime.now(self.tz) - self.retention
        with self._lock:
            self._claims_since_prune = 0
            old = [r["_row"] for r in self.backend.get_rows(PROCESSED_UPDATES)
                   if (ts := parse_iso_datetime(r.get("Received_At"))) is not None and ts < cutoff]
            if old:
                try:
                    self.backend.delete_rows(PROCESSED_UPDATES, old)
                except Exception:  # noqa: BLE001 - pruning is best effort
                    logger.exception("Failed to prune processed updates")
                    return 0
            return len(old)
