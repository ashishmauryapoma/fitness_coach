"""Date and time helpers. All "today" logic is timezone-aware."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Iterator, Optional
from zoneinfo import ZoneInfo


def now(tz: ZoneInfo) -> datetime:
    return datetime.now(tz)


def today(tz: ZoneInfo) -> date:
    return now(tz).date()


def parse_iso_date(value) -> Optional[date]:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except ValueError:
        return None


def parse_iso_datetime(value) -> Optional[datetime]:
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value).strip())
    except ValueError:
        return None


def week_bounds(d: date) -> tuple[date, date]:
    """Monday..Sunday week containing d."""
    start = d - timedelta(days=d.weekday())
    return start, start + timedelta(days=6)


def month_bounds(d: date) -> tuple[date, date]:
    start = d.replace(day=1)
    next_month = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
    return start, next_month - timedelta(days=1)


def previous_month_start(d: date) -> date:
    first = d.replace(day=1)
    return (first - timedelta(days=1)).replace(day=1)


def daterange(start: date, end: date) -> Iterator[date]:
    current = start
    while current <= end:
        yield current
        current += timedelta(days=1)


def format_date(d: date) -> str:
    return d.strftime("%a, %d %b %Y")


def format_short_date(d: date) -> str:
    return d.strftime("%d %b")


def format_duration(minutes: Optional[float]) -> str:
    if minutes is None:
        return "—"
    if minutes < 1:
        return f"{round(minutes * 60)} s"
    total_seconds = round(minutes * 60)
    hours, rem = divmod(total_seconds, 3600)
    mins, secs = divmod(rem, 60)
    if hours:
        return f"{hours} h {mins:02d} min"
    if secs:
        return f"{mins} min {secs:02d} s"
    return f"{mins} min"


def format_pace(min_per_km: Optional[float]) -> str:
    if min_per_km is None:
        return "—"
    total_seconds = round(min_per_km * 60)
    mins, secs = divmod(total_seconds, 60)
    return f"{mins}:{secs:02d} min/km"


def format_number(value: Optional[float], digits: int = 2) -> str:
    if value is None:
        return "—"
    if float(value).is_integer():
        return str(int(value))
    return f"{value:.{digits}f}".rstrip("0").rstrip(".")
