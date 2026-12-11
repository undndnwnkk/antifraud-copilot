from datetime import UTC, datetime

import pytest

from generator.clock import START, local_to_utc, window_end


@pytest.mark.parametrize(
    ("timezone", "expected"),
    [
        ("Europe/Moscow", datetime(2026, 11, 2, 3, 30, tzinfo=UTC)),
        ("Asia/Novosibirsk", datetime(2026, 11, 1, 23, 30, tzinfo=UTC)),
        ("Asia/Vladivostok", datetime(2026, 11, 1, 20, 30, tzinfo=UTC)),
    ],
)
def test_local_to_utc(timezone: str, expected: datetime) -> None:
    assert local_to_utc(START, 1, 6, 30, timezone) == expected


def test_window_end() -> None:
    assert window_end(START, 30) == datetime(2026, 12, 1, tzinfo=UTC)
