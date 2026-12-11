from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

START = datetime(2026, 11, 1, tzinfo=UTC)


def local_to_utc(start: datetime, day: int, hour: int, minute: int, timezone: str) -> datetime:
    local_date = start.date() + timedelta(days=day)
    local = datetime.combine(local_date, time(hour, minute), tzinfo=ZoneInfo(timezone))
    return local.astimezone(UTC)


def window_end(start: datetime, days: int) -> datetime:
    return start + timedelta(days=days)
