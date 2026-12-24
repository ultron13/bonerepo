from datetime import UTC, datetime, timedelta

import pytest

from plimsoll_api.security.api_keys import expiring_soon

NOW = datetime(2026, 12, 24, tzinfo=UTC)


@pytest.mark.parametrize(
    ("life", "left", "soon"),
    [
        (365, 31, False),
        (365, 29, True),
        (365, 0.1, True),
        # A key made for a month does not warn from its first day.
        (30, 29, False),
        (30, 9, True),
        # Stopped, which is not the same as about to.
        (365, 0, False),
        (365, -1, False),
        (0, 0, False),
    ],
)
def test_a_key_is_expiring_in_its_last_month_or_last_third(
    life: float, left: float, soon: bool
) -> None:
    expires = NOW + timedelta(days=left)
    assert expiring_soon(expires - timedelta(days=life), expires, NOW) is soon


def test_a_key_without_an_end_is_never_expiring() -> None:
    assert not expiring_soon(NOW - timedelta(days=5000), None, NOW)
