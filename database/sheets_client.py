"""Storage backends: Google Sheets (production) and in-memory (tests/local dev).

Both expose the same small interface used by the repositories:

    ensure_schema()                          create spreadsheet/worksheets/headers
    get_rows(sheet) -> list[dict]            rows as dicts, each with "_row" (1-based sheet row)
    append_rows(sheet, rows)                 append dict rows in header order (RAW input)
    update_row_fields(sheet, row, fields)    update specific cells of one row
    delete_rows(sheet, row_numbers)          only used to prune Processed_Updates
    health() -> dict

Writes are serialised with a lock, retried on rate limits / transient errors,
and always use RAW input so user text is never interpreted as a formula.
"""
from __future__ import annotations

import copy
import logging
import random
import threading
import time
from typing import Any, Callable, Optional

from database.schema import SCHEMA

logger = logging.getLogger(__name__)


class StorageError(Exception):
    """Raised when the storage backend cannot complete an operation."""


def _col_letter(index: int) -> str:
    """0-based column index -> A1 column letters."""
    letters = ""
    index += 1
    while index:
        index, rem = divmod(index - 1, 26)
        letters = chr(65 + rem) + letters
    return letters


def _cell_value(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, (int, float, str)):
        return value
    return str(value)


class InMemoryBackend:
    """Thread-safe in-memory implementation with the same semantics as Sheets."""

    def __init__(self, schema: Optional[dict[str, list[str]]] = None):
        self.schema = copy.deepcopy(schema or SCHEMA)
        self._data: dict[str, list[list[Any]]] = {}
        self._lock = threading.RLock()

    def ensure_schema(self) -> None:
        with self._lock:
            for sheet in self.schema:
                self._data.setdefault(sheet, [])

    def _headers(self, sheet: str) -> list[str]:
        if sheet not in self.schema:
            raise StorageError(f"Unknown sheet {sheet}")
        return self.schema[sheet]

    def get_rows(self, sheet: str) -> list[dict]:
        with self._lock:
            headers = self._headers(sheet)
            out = []
            for idx, values in enumerate(self._data.get(sheet, [])):
                row = {h: (values[i] if i < len(values) else "") for i, h in enumerate(headers)}
                row["_row"] = idx + 2
                out.append(row)
            return out

    def append_rows(self, sheet: str, rows: list[dict]) -> None:
        if not rows:
            return
        with self._lock:
            headers = self._headers(sheet)
            self._data.setdefault(sheet, []).extend(
                [[_cell_value(r.get(h)) for h in headers] for r in rows])

    def update_row_fields(self, sheet: str, row_number: int, fields: dict) -> None:
        with self._lock:
            headers = self._headers(sheet)
            values = self._data[sheet][row_number - 2]
            for key, value in fields.items():
                values[headers.index(key)] = _cell_value(value)

    def delete_rows(self, sheet: str, row_numbers: list[int]) -> None:
        with self._lock:
            for row_number in sorted(row_numbers, reverse=True):
                del self._data[sheet][row_number - 2]

    def health(self) -> dict:
        return {"backend": "memory", "ok": True, "persistent": False}


class GoogleSheetsBackend:
    """gspread-based backend with retries, header management and a short read cache."""

    RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}

    def __init__(self, service_account_info: dict, spreadsheet_id: str = "",
                 title: str = "AI Fitness Coach", share_with: str = "",
                 cache_ttl_seconds: float = 15.0, max_retries: int = 5):
        import gspread  # imported lazily so tests don't need network libs configured

        self._gspread = gspread
        self._client = gspread.service_account_from_dict(service_account_info)
        self.service_account_email = service_account_info.get("client_email", "")
        self.spreadsheet_id = spreadsheet_id
        self.title = title
        self.share_with = share_with
        self.cache_ttl = cache_ttl_seconds
        self.max_retries = max_retries
        self._spreadsheet = None
        self._worksheets: dict[str, Any] = {}
        self._headers: dict[str, list[str]] = {}
        self._cache: dict[str, tuple[float, list[dict]]] = {}
        self._lock = threading.RLock()
        self._last_health: tuple[float, dict] | None = None

    # ---- retry helper -------------------------------------------------------
    def _with_retry(self, description: str, func: Callable[[], Any]) -> Any:
        import requests

        delay = 1.0
        for attempt in range(1, self.max_retries + 1):
            try:
                return func()
            except self._gspread.exceptions.APIError as exc:
                status = getattr(getattr(exc, "response", None), "status_code", None)
                if status in self.RETRYABLE_STATUS and attempt < self.max_retries:
                    logger.warning("Sheets %s failed with %s (attempt %d), retrying", description, status, attempt)
                else:
                    logger.error("Sheets %s failed with status %s", description, status)
                    raise StorageError(f"Google Sheets {description} failed") from exc
            except (requests.ConnectionError, requests.Timeout) as exc:
                if attempt >= self.max_retries:
                    raise StorageError(f"Google Sheets {description} failed (network)") from exc
                logger.warning("Sheets %s network error (attempt %d), retrying", description, attempt)
            time.sleep(delay + random.uniform(0, 0.5))
            delay = min(delay * 2, 30)
        raise StorageError(f"Google Sheets {description} failed")

    # ---- schema --------------------------------------------------------------
    def _open_spreadsheet(self):
        gspread = self._gspread
        if self.spreadsheet_id:
            return self._with_retry("open spreadsheet", lambda: self._client.open_by_key(self.spreadsheet_id))
        try:
            sh = self._with_retry("open by title", lambda: self._client.open(self.title))
            logger.info("Using existing spreadsheet %r (id %s). Set GOOGLE_SHEETS_ID to pin it.", self.title, sh.id)
            return sh
        except (StorageError, gspread.exceptions.SpreadsheetNotFound):
            pass
        logger.info("Creating spreadsheet %r", self.title)
        sh = self._with_retry("create spreadsheet", lambda: self._client.create(self.title))
        if self.share_with:
            self._with_retry("share spreadsheet",
                             lambda: sh.share(self.share_with, perm_type="user", role="writer", notify=False))
        logger.warning("Created spreadsheet id %s — set GOOGLE_SHEETS_ID=%s so it is always reused.", sh.id, sh.id)
        return sh

    def ensure_schema(self) -> None:
        with self._lock:
            sh = self._open_spreadsheet()
            self._spreadsheet = sh
            self.spreadsheet_id = sh.id
            existing = {ws.title: ws for ws in self._with_retry("list worksheets", sh.worksheets)}
            for sheet, headers in SCHEMA.items():
                ws = existing.get(sheet)
                if ws is None:
                    ws = self._with_retry(f"add worksheet {sheet}",
                                          lambda s=sheet, h=headers: sh.add_worksheet(title=s, rows=1000, cols=max(len(h), 10)))
                current = self._with_retry(f"read header {sheet}", lambda w=ws: w.row_values(1))
                if not current:
                    final = list(headers)
                elif current[: len(headers)] == headers or set(headers).issubset(current):
                    final = current
                elif headers[: len(current)] == current:
                    final = list(headers)  # schema extended with new trailing columns
                else:
                    raise StorageError(f"Worksheet {sheet} has unexpected headers; fix them manually.")
                if final != current:
                    if ws.col_count < len(final):
                        self._with_retry(f"resize {sheet}", lambda w=ws, n=len(final): w.add_cols(n - w.col_count))
                    rng = f"A1:{_col_letter(len(final) - 1)}1"
                    self._with_retry(f"write header {sheet}",
                                     lambda w=ws, r=rng, f=final: w.update(range_name=r, values=[f], value_input_option="RAW"))
                    try:
                        ws.freeze(rows=1)
                    except Exception:  # noqa: BLE001 - cosmetic only
                        pass
                self._worksheets[sheet] = ws
                self._headers[sheet] = final
            default = existing.get("Sheet1")
            if default is not None and len(existing) == 1 and "Sheet1" not in SCHEMA:
                try:
                    sh.del_worksheet(default)
                except Exception:  # noqa: BLE001
                    pass
            logger.info("Google Sheets schema ready (%d worksheets)", len(SCHEMA))

    def _ws(self, sheet: str):
        if sheet not in self._worksheets:
            self.ensure_schema()
        return self._worksheets[sheet]

    # ---- data operations ------------------------------------------------------
    def get_rows(self, sheet: str) -> list[dict]:
        with self._lock:
            cached = self._cache.get(sheet)
            if cached and time.monotonic() - cached[0] < self.cache_ttl:
                return [dict(r) for r in cached[1]]
            ws = self._ws(sheet)
            values = self._with_retry(f"read {sheet}", lambda: ws.get_all_values(value_render_option="UNFORMATTED_VALUE"))
            headers = self._headers[sheet]
            rows = []
            for idx, raw in enumerate(values[1:]):
                if not any(str(v).strip() for v in raw):
                    continue
                row = {h: (raw[i] if i < len(raw) else "") for i, h in enumerate(headers)}
                row["_row"] = idx + 2
                rows.append(row)
            self._cache[sheet] = (time.monotonic(), rows)
            return [dict(r) for r in rows]

    def append_rows(self, sheet: str, rows: list[dict]) -> None:
        if not rows:
            return
        with self._lock:
            ws = self._ws(sheet)
            headers = self._headers[sheet]
            values = [[_cell_value(r.get(h)) for h in headers] for r in rows]
            self._with_retry(f"append {sheet}", lambda: ws.append_rows(
                values, value_input_option="RAW", insert_data_option="INSERT_ROWS", table_range="A1"))
            self._cache.pop(sheet, None)

    def update_row_fields(self, sheet: str, row_number: int, fields: dict) -> None:
        with self._lock:
            ws = self._ws(sheet)
            headers = self._headers[sheet]
            data = [{"range": f"{_col_letter(headers.index(k))}{row_number}", "values": [[_cell_value(v)]]}
                    for k, v in fields.items()]
            self._with_retry(f"update {sheet}", lambda: ws.batch_update(data, value_input_option="RAW"))
            self._cache.pop(sheet, None)

    def delete_rows(self, sheet: str, row_numbers: list[int]) -> None:
        if not row_numbers:
            return
        with self._lock:
            ws = self._ws(sheet)
            ordered = sorted(row_numbers)
            # delete contiguous runs from the bottom up so row numbers stay valid
            runs: list[tuple[int, int]] = []
            for n in ordered:
                if runs and n == runs[-1][1] + 1:
                    runs[-1] = (runs[-1][0], n)
                else:
                    runs.append((n, n))
            for start, end in reversed(runs):
                self._with_retry(f"prune {sheet}", lambda s=start, e=end: ws.delete_rows(s, e))
            self._cache.pop(sheet, None)

    def health(self) -> dict:
        now = time.monotonic()
        if self._last_health and now - self._last_health[0] < 60:
            return self._last_health[1]
        try:
            sh = self._spreadsheet or self._open_spreadsheet()
            result = {"backend": "google_sheets", "ok": True, "worksheets": len(self._worksheets) or None,
                      "title": sh.title}
        except Exception:  # noqa: BLE001 - health must never raise
            result = {"backend": "google_sheets", "ok": False}
        self._last_health = (now, result)
        return result
