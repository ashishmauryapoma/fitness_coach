"""Exercise_Logs access. Rows are append-only: corrections mark the old row
"superseded" (or "deleted") and add a new linked row; history is never overwritten."""
from __future__ import annotations

import hashlib
import uuid
from datetime import date, datetime, timedelta
from typing import Any, Iterable, Optional
from zoneinfo import ZoneInfo

from database.schema import EXERCISE_LOGS
from utils import exercise_catalog as catalog
from utils.date_utils import parse_iso_date, parse_iso_datetime
from utils.validators import ExerciseEntry

STATUS_ACTIVE = "active"
STATUS_SUPERSEDED = "superseded"
STATUS_DELETED = "deleted"


# ---- value parsing helpers (shared by other repositories) ---------------------
def as_int(value: Any) -> Optional[int]:
    if value in (None, ""):
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def as_float(value: Any) -> Optional[float]:
    if value in (None, ""):
        return None
    try:
        return float(str(value).replace(",", ".")) if isinstance(value, str) else float(value)
    except (TypeError, ValueError):
        return None


def as_int_list(value: Any) -> Optional[list[int]]:
    if value in (None, ""):
        return None
    if isinstance(value, (int, float)):
        return [int(value)]
    parts = [p.strip() for p in str(value).split(",") if p.strip()]
    try:
        return [int(float(p)) for p in parts] or None
    except ValueError:
        return None


def new_id(prefix: str, d: Optional[date] = None) -> str:
    stamp = (d or date.today()).strftime("%Y%m%d")
    return f"{prefix}-{stamp}-{uuid.uuid4().hex[:8]}"


def fingerprint(user_id: int, entry: ExerciseEntry) -> str:
    parts = [
        str(user_id), entry.date.isoformat(), entry.name.lower(), str(entry.sets or ""),
        ",".join(map(str, entry.reps_per_set or [])), str(entry.total_reps or ""),
        f"{entry.weight_kg:g}" if entry.weight_kg is not None else "",
        f"{entry.distance_km:g}" if entry.distance_km is not None else "",
        f"{entry.duration_minutes:g}" if entry.duration_minutes is not None else "",
    ]
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:16]


def parse_log_row(row: dict) -> dict:
    return {
        "log_id": str(row.get("Log_ID", "")),
        "user_id": as_int(row.get("User_ID")),
        "date": parse_iso_date(row.get("Date")),
        "timestamp": str(row.get("Timestamp", "")),
        "name": str(row.get("Exercise_Name", "")),
        "category": str(row.get("Category", "")),
        "sets": as_int(row.get("Sets")),
        "reps_per_set": as_int_list(row.get("Reps_Per_Set")),
        "total_reps": as_int(row.get("Total_Reps")),
        "weight_kg": as_float(row.get("Weight_KG")),
        "distance_km": as_float(row.get("Distance_KM")),
        "duration_minutes": as_float(row.get("Duration_Minutes")),
        "notes": str(row.get("Notes", "")),
        "source": str(row.get("Source", "")),
        "created_at": parse_iso_datetime(row.get("Created_At")),
        "status": str(row.get("Status") or STATUS_ACTIVE),
        "corrects": str(row.get("Corrects_Log_ID", "")),
        "fingerprint": str(row.get("Fingerprint", "")),
        "message_id": str(row.get("Message_ID", "")),
        "batch_id": str(row.get("Batch_ID", "")),
        "_row": row.get("_row"),
    }


def entry_to_row(user_id: int, entry: ExerciseEntry, *, log_id: str, timestamp: datetime, created_at: datetime,
                 source: str, message_id: str = "", batch_id: str = "", corrects: str = "") -> dict:
    notes = entry.notes
    if entry.assumptions:
        notes = (notes + " | " if notes else "") + "; ".join(entry.assumptions)
    return {
        "Log_ID": log_id,
        "User_ID": user_id,
        "Date": entry.date.isoformat(),
        "Timestamp": timestamp.isoformat(timespec="seconds"),
        "Exercise_Name": entry.name,
        "Category": entry.category,
        "Sets": entry.sets,
        "Reps_Per_Set": ",".join(map(str, entry.reps_per_set)) if entry.reps_per_set else "",
        "Total_Reps": entry.total_reps,
        "Weight_KG": entry.weight_kg,
        "Distance_KM": entry.distance_km,
        "Duration_Minutes": entry.duration_minutes,
        "Notes": notes,
        "Source": source,
        "Created_At": created_at.isoformat(timespec="seconds"),
        "Status": STATUS_ACTIVE,
        "Corrects_Log_ID": corrects,
        "Fingerprint": fingerprint(user_id, entry),
        "Message_ID": message_id,
        "Batch_ID": batch_id,
    }


def record_to_entry(record: dict) -> ExerciseEntry:
    return ExerciseEntry(
        name=record["name"], category=record["category"], date=record["date"], sets=record["sets"],
        reps_per_set=record["reps_per_set"], total_reps=record["total_reps"], weight_kg=record["weight_kg"],
        distance_km=record["distance_km"], duration_minutes=record["duration_minutes"], notes=record["notes"],
    )


class ExerciseRepository:
    def __init__(self, backend, tz: ZoneInfo):
        self.backend = backend
        self.tz = tz

    # ---- reads ---------------------------------------------------------------
    def _all(self, user_id: int) -> list[dict]:
        return [r for r in (parse_log_row(x) for x in self.backend.get_rows(EXERCISE_LOGS))
                if r["user_id"] == user_id and r["date"] is not None]

    def list(self, user_id: int, start: Optional[date] = None, end: Optional[date] = None,
             include_inactive: bool = False, include_rest: bool = True) -> list[dict]:
        out = []
        for r in self._all(user_id):
            if not include_inactive and r["status"] != STATUS_ACTIVE:
                continue
            if not include_rest and r["category"] == catalog.REST_CATEGORY:
                continue
            if start and r["date"] < start:
                continue
            if end and r["date"] > end:
                continue
            out.append(r)
        out.sort(key=lambda r: (r["date"], r["timestamp"], r["_row"] or 0))
        return out

    def recent(self, user_id: int, limit: int = 10) -> list[dict]:
        records = self.list(user_id)
        records.sort(key=lambda r: (r["created_at"] or datetime.min.replace(tzinfo=self.tz), r["log_id"]), reverse=True)
        return records[:limit]

    def get(self, user_id: int, log_id: str) -> Optional[dict]:
        return next((r for r in self._all(user_id) if r["log_id"] == log_id), None)

    def by_batch(self, user_id: int, batch_id: str) -> list[dict]:
        return [r for r in self._all(user_id) if r["batch_id"] == batch_id and r["status"] == STATUS_ACTIVE]

    def message_already_logged(self, user_id: int, message_id: str) -> bool:
        return bool(message_id) and any(r["message_id"] == message_id for r in self._all(user_id))

    def find_recent_duplicates(self, user_id: int, entries: Iterable[ExerciseEntry], window_minutes: int,
                               now: datetime) -> list[tuple[ExerciseEntry, dict]]:
        """Entries identical to an active record created within the window."""
        if window_minutes <= 0:
            return []
        cutoff = now - timedelta(minutes=window_minutes)
        active = [r for r in self._all(user_id) if r["status"] == STATUS_ACTIVE]
        dupes = []
        for entry in entries:
            fp = fingerprint(user_id, entry)
            match = next((r for r in active if r["fingerprint"] == fp and r["created_at"]
                          and r["created_at"] >= cutoff), None)
            if match:
                dupes.append((entry, match))
        return dupes

    def find_correction_target(self, user_id: int, name: Optional[str], on_date: Optional[date]) -> Optional[dict]:
        candidates = [r for r in self._all(user_id)
                      if r["status"] == STATUS_ACTIVE and r["category"] != catalog.REST_CATEGORY]
        if name:
            canonical = catalog.canonical_name(name).lower()
            candidates = [r for r in candidates if r["name"].lower() == canonical]
        if on_date:
            candidates = [r for r in candidates if r["date"] == on_date]
        if not candidates:
            return None
        return max(candidates, key=lambda r: (r["created_at"] or datetime.min.replace(tzinfo=self.tz), r["_row"] or 0))

    # ---- writes ----------------------------------------------------------------
    def add_entries(self, user_id: int, entries: list[ExerciseEntry], *, source: str, message_id: str = "",
                    batch_id: str = "", timestamp: Optional[datetime] = None, corrects: str = "") -> list[dict]:
        now = datetime.now(self.tz)
        rows = [entry_to_row(user_id, e, log_id=new_id("EX", e.date), timestamp=timestamp or now, created_at=now,
                             source=source, message_id=message_id, batch_id=batch_id, corrects=corrects)
                for e in entries]
        self.backend.append_rows(EXERCISE_LOGS, rows)
        return [parse_log_row(r) for r in rows]

    def add_rest_day(self, user_id: int, on_date: date, note: str, message_id: str = "") -> dict:
        entry = ExerciseEntry(name=catalog.REST_EXERCISE_NAME, category=catalog.REST_CATEGORY, date=on_date, notes=note)
        return self.add_entries(user_id, [entry], source="telegram:/rest", message_id=message_id)[0]

    def set_status(self, user_id: int, log_id: str, status: str) -> bool:
        record = self.get(user_id, log_id)
        if not record or record["_row"] is None:
            return False
        self.backend.update_row_fields(EXERCISE_LOGS, record["_row"], {"Status": status})
        return True
