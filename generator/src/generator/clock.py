from datetime import UTC, datetime, timedelta

START = datetime(2026, 11, 1, tzinfo=UTC)


def add_time(start: datetime, days: int, hours: int, minutes: int) -> datetime:
    return start + timedelta(days=days, hours=hours, minutes=minutes)


def window_end(start: datetime, days: int) -> datetime:
    return start + timedelta(days=days)
