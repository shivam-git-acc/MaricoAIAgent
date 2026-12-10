"""Time source.

Two distinct notions of time exist in this system and conflating them breaks the
business rules:

``now()``       real wall-clock time -- used for audit timestamps, order created_at,
                callback scheduling. Monotonically real.

``as_of()``     the *dataset's* today (default 2026-11-20). Every Purchase_History row
                in the supplied workbook satisfies
                ``Order_Date + Days_Since_Last_Order = 2026-11-20`` and every
                Distributor_Inventory row is stamped 2026-11-20. Reorder-due ratios and
                stock freshness are therefore computed against this date. Using the real
                clock instead would make all 100 retailers look overdue and every stock
                snapshot look stale, which would silently poison recommendations.
"""

from __future__ import annotations

import datetime as dt
from typing import Protocol

from app.config import Settings, get_settings

UTC = dt.timezone.utc
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))


class Clock(Protocol):
    def now(self) -> dt.datetime: ...
    def as_of(self) -> dt.date: ...


class SystemClock:
    """Real time for audit; configured as-of date for dataset reasoning."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()

    def now(self) -> dt.datetime:
        return dt.datetime.now(tz=UTC)

    def now_ist(self) -> dt.datetime:
        return dt.datetime.now(tz=IST)

    def as_of(self) -> dt.date:
        return self._settings.data_as_of_date


class FrozenClock:
    """Deterministic clock for tests and reproducible scenario runs."""

    def __init__(self, now: dt.datetime, as_of: dt.date | None = None) -> None:
        if now.tzinfo is None:
            now = now.replace(tzinfo=UTC)
        self._now = now
        self._as_of = as_of or now.date()

    def now(self) -> dt.datetime:
        return self._now

    def now_ist(self) -> dt.datetime:
        return self._now.astimezone(IST)

    def as_of(self) -> dt.date:
        return self._as_of

    def advance(self, **kwargs: float) -> None:
        self._now += dt.timedelta(**kwargs)
