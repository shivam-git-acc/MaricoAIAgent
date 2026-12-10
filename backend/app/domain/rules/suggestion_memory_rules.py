"""How long a refused suggestion stays refused, across calls.

Within one call the rule is absolute: a product the retailer turned down is struck from
the ranked list and cannot come round again. Between calls it cannot be absolute in
either direction. Never offering it again throws away a real sale -- a shopkeeper who
said no in October because the shelf was full is a different shopkeeper in January.
Offering it on the next call is worse: it is the single clearest signal that nobody was
listening, and it is what makes an automated caller feel automated.

So a refusal decays, and it decays more slowly each time it is repeated. One no is a
circumstance; three is a preference, and a preference deserves to be remembered for a
season rather than a fortnight.

Pure arithmetic on purpose: the business can read these numbers, argue with them and
change them without touching a query.
"""

from __future__ import annotations

import datetime as dt

# Declines, in order, to the days a product stays out of the ranked list afterwards.
# The last value applies to every further decline.
_COOLING_OFF_DAYS: tuple[int, ...] = (21, 60, 150)


def cooling_off_days(decline_count: int) -> int:
    """How long a product stays suppressed after being refused this many times."""
    if decline_count < 1:
        return 0
    index = min(decline_count, len(_COOLING_OFF_DAYS)) - 1
    return _COOLING_OFF_DAYS[index]


def is_suppressed(
    *,
    decline_count: int,
    last_declined_at: dt.date | None,
    as_of: dt.date,
) -> bool:
    """Whether a previously refused product should be kept out of today's ranking.

    ``as_of`` is the dataset's own today, not the wall clock, for the same reason every
    other date in this system is judged against it: a demo run in December must reason
    about a book of business whose last orders were placed in November.
    """
    if decline_count < 1 or last_declined_at is None:
        return False
    days = cooling_off_days(decline_count)
    return (as_of - last_declined_at).days < days


def days_until_eligible(
    *,
    decline_count: int,
    last_declined_at: dt.date | None,
    as_of: dt.date,
) -> int:
    """How much longer the suppression has to run. Zero once it is over.

    Published so the console can say *why* a product a reviewer expects to see is
    missing from the ranked list. A recommendation that silently disappears looks like
    a bug, and "declined twice, back in 34 days" is the difference between a rule and
    an accident.
    """
    if not is_suppressed(
        decline_count=decline_count, last_declined_at=last_declined_at, as_of=as_of
    ):
        return 0
    assert last_declined_at is not None
    return cooling_off_days(decline_count) - (as_of - last_declined_at).days
