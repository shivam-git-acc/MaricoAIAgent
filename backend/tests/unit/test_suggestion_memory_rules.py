"""A refusal that outlives the call it happened in.

Suggestion memory was per-call: offered and declined SKUs lived on the session row, so
calling the same retailer twice re-pitched what they had just turned down. On a book
where retailers are called every few days, that is the behaviour a shopkeeper notices
first and remembers longest.
"""

from __future__ import annotations

import datetime as dt

import pytest

from app.domain.rules.suggestion_memory_rules import (
    cooling_off_days,
    days_until_eligible,
    is_suppressed,
)

TODAY = dt.date(2026, 11, 20)


class TestARefusalDecays:
    def test_one_no_is_a_circumstance(self) -> None:
        """Three weeks, not forever. A full shelf in October is not a preference."""
        assert cooling_off_days(1) == 21

    def test_repeating_it_makes_it_last_longer(self) -> None:
        assert cooling_off_days(2) > cooling_off_days(1)
        assert cooling_off_days(3) > cooling_off_days(2)

    def test_it_stops_growing(self) -> None:
        """Otherwise a fourth no becomes a permanent ban by arithmetic rather than by
        anyone deciding one."""
        assert cooling_off_days(9) == cooling_off_days(3)

    def test_never_refused_means_no_wait(self) -> None:
        assert cooling_off_days(0) == 0


class TestWhatIsKeptOutOfTodaysRanking:
    def test_refused_yesterday_is_suppressed(self) -> None:
        assert is_suppressed(
            decline_count=1, last_declined_at=TODAY - dt.timedelta(days=1), as_of=TODAY
        )

    def test_refused_long_enough_ago_is_offerable_again(self) -> None:
        assert not is_suppressed(
            decline_count=1, last_declined_at=TODAY - dt.timedelta(days=22), as_of=TODAY
        )

    def test_the_boundary_day_releases_it(self) -> None:
        assert not is_suppressed(
            decline_count=1, last_declined_at=TODAY - dt.timedelta(days=21), as_of=TODAY
        )

    def test_a_second_refusal_holds_it_past_the_first_window(self) -> None:
        declined = TODAY - dt.timedelta(days=30)
        assert not is_suppressed(decline_count=1, last_declined_at=declined, as_of=TODAY)
        assert is_suppressed(decline_count=2, last_declined_at=declined, as_of=TODAY)

    def test_a_product_never_refused_is_never_suppressed(self) -> None:
        assert not is_suppressed(decline_count=0, last_declined_at=None, as_of=TODAY)

    def test_a_count_without_a_date_suppresses_nothing(self) -> None:
        """Rather than suppressing forever on incomplete data."""
        assert not is_suppressed(decline_count=3, last_declined_at=None, as_of=TODAY)


class TestItCanSayWhy:
    def test_it_reports_the_days_left(self) -> None:
        """A recommendation that silently vanishes looks like a bug."""
        left = days_until_eligible(
            decline_count=1, last_declined_at=TODAY - dt.timedelta(days=5), as_of=TODAY
        )
        assert left == 16

    def test_nothing_left_to_wait_reads_as_zero(self) -> None:
        assert days_until_eligible(
            decline_count=1, last_declined_at=TODAY - dt.timedelta(days=40), as_of=TODAY
        ) == 0

    @pytest.mark.parametrize("count", [1, 2, 3, 7])
    def test_the_wait_never_exceeds_the_window(self, count: int) -> None:
        left = days_until_eligible(
            decline_count=count, last_declined_at=TODAY, as_of=TODAY
        )
        assert left == cooling_off_days(count)
