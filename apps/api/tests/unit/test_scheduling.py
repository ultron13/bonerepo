from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from plimsoll_api.scheduling import BadSchedule, check, upcoming

BERLIN = ZoneInfo("Europe/Berlin")


def test_nine_in_the_morning_is_that_in_summer_and_in_winter() -> None:
    before = datetime(2027, 3, 26, 12, tzinfo=UTC)
    due = upcoming("0 9 * * *", "Europe/Berlin", before, 3)
    assert [moment.astimezone(UTC).hour for moment in due] == [8, 7, 7]


@pytest.mark.parametrize(
    ("night", "first"),
    # In March there is no half past two. In October there are two of them.
    [
        (datetime(2027, 3, 27, 12, tzinfo=BERLIN), "2027-03-28T01:00:00+00:00"),
        (datetime(2027, 10, 30, 12, tzinfo=BERLIN), "2027-10-31T00:30:00+00:00"),
    ],
)
def test_once_a_night_when_the_clocks_change(night: datetime, first: str) -> None:
    due = upcoming("30 2 * * *", "Europe/Berlin", night, 4)
    assert due[0].astimezone(UTC).isoformat() == first
    days = [moment.astimezone(BERLIN).date() for moment in due]
    assert len(set(days)) == 4


def test_the_next_is_later_than_the_last() -> None:
    now = datetime(2027, 1, 1, 9, tzinfo=UTC)
    assert upcoming("0 9 * * *", "UTC", now) == [datetime(2027, 1, 2, 9, tzinfo=UTC)]


@pytest.mark.parametrize(
    ("cron", "timezone", "said"),
    [
        ("* * * * *", "UTC", "five minutes apart"),
        ("0,3 9 * * *", "UTC", "five minutes apart"),
        ("0 0 30 2 *", "UTC", "not a schedule"),
        ("0 25 * * *", "UTC", "not a schedule"),
        ("@daily", "UTC", "five fields"),
        ("0 0 9 * * *", "UTC", "five fields"),
        ("0 9 * * *", "Mars/Olympus", "not a time zone"),
        ("0 9 * * *", "../../etc/passwd", "not a time zone"),
    ],
)
def test_what_is_not_a_schedule(cron: str, timezone: str, said: str) -> None:
    with pytest.raises(BadSchedule, match=said):
        check(cron, timezone, datetime(2027, 1, 1, tzinfo=UTC))


def test_what_is() -> None:
    now = datetime(2027, 1, 1, tzinfo=UTC)
    for cron in ("0 2 * * *", "*/5 * * * *", "30 6 * * 1-5", "0 0 1 */3 *", "0 0 29 2 *"):
        check(cron, "Europe/Berlin", now)
