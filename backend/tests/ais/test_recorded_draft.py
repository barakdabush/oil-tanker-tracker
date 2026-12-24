"""Undoing the scale error in drafts stored before 2026-12-03."""

from datetime import datetime, timezone

import pytest

from app.utils.cargo import recorded_draft_m

BEFORE_FIX = datetime(2026, 12, 1, tzinfo=timezone.utc)
LEFTOVER = datetime(2026, 12, 3, 18, tzinfo=timezone.utc)
LATER = datetime(2026, 12, 20, tzinfo=timezone.utc)


@pytest.mark.parametrize(
    "stored, when, length, metres",
    [
        (2.16, BEFORE_FIX, 333.0, 21.6),
        (1.6, BEFORE_FIX, None, 16.0),  # length unknown, but every draft of that time was divided
        (0.66, BEFORE_FIX, 90.0, 6.6),
        (2.16, LEFTOVER, 333.0, 21.6),  # not reported again since the fix
        (1.6, LEFTOVER, None, 16.0),
        (2.2, LEFTOVER, 80.0, 2.2),  # normal for a small ship
        (14.1, LEFTOVER, 333.0, 14.1),
        (2.0, LATER, 333.0, None),  # a wrong report, not the scale error
        (14.1, LATER, 333.0, 14.1),
        (None, BEFORE_FIX, 333.0, None),
        (0.0, BEFORE_FIX, 333.0, None),
    ],
)
def test_recorded_draft(stored, when, length, metres):
    assert recorded_draft_m(stored, when, length) == metres
