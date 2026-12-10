"""What a retailer has been offered and has refused, across calls.

Reads answer one question -- "what should stay out of today's ranking for this
retailer" -- and writes are upserts keyed on (retailer, SKU). The decision of *how long*
a refusal lasts is not here: it is a pure rule in the domain layer, so the business can
read and change it without touching SQL.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.rules.suggestion_memory_rules import days_until_eligible, is_suppressed
from app.infrastructure.db import models


class SqlSuggestionMemoryRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def record_offered(
        self,
        retailer_id: str,
        sku_ids: Iterable[str],
        *,
        on: dt.date,
        session_id: str | None = None,
    ) -> None:
        await self._bump(
            retailer_id, sku_ids, on=on, session_id=session_id, declined=False
        )

    async def record_declined(
        self,
        retailer_id: str,
        sku_ids: Iterable[str],
        *,
        on: dt.date,
        session_id: str | None = None,
    ) -> None:
        await self._bump(
            retailer_id, sku_ids, on=on, session_id=session_id, declined=True
        )

    async def _bump(
        self,
        retailer_id: str,
        sku_ids: Iterable[str],
        *,
        on: dt.date,
        session_id: str | None,
        declined: bool,
    ) -> None:
        wanted = [sku for sku in dict.fromkeys(sku_ids) if sku]
        if not wanted:
            return
        table = models.RetailerSuggestionRow.__table__
        for sku_id in wanted:
            statement = insert(table).values(
                retailer_id=retailer_id,
                sku_id=sku_id,
                offer_count=0 if declined else 1,
                decline_count=1 if declined else 0,
                last_offered_on=None if declined else on,
                last_declined_on=on if declined else None,
                last_session_id=session_id,
            )
            # An upsert rather than read-modify-write: two tools in one turn can report
            # the same product, and a lost update here would quietly under-count a
            # refusal, which is the number the cooling-off period is derived from.
            column = (
                table.c.decline_count if declined else table.c.offer_count
            )
            update_set = {
                "decline_count" if declined else "offer_count": column + 1,
                "last_declined_on" if declined else "last_offered_on": on,
                "last_session_id": session_id,
            }
            await self._session.execute(
                statement.on_conflict_do_update(
                    index_elements=[table.c.retailer_id, table.c.sku_id],
                    set_=update_set,
                )
            )

    async def suppressed(
        self, retailer_id: str, *, as_of: dt.date
    ) -> dict[str, int]:
        """SKUs to keep out of today's ranking, each with the days left to wait.

        Returns the wait as well as the set, because a recommendation that silently
        disappears looks like a bug to whoever is reading the console. "Declined twice,
        back in 34 days" is a rule; an absence is an accident.
        """
        rows = (
            await self._session.execute(
                select(models.RetailerSuggestionRow).where(
                    models.RetailerSuggestionRow.retailer_id == retailer_id,
                    models.RetailerSuggestionRow.decline_count > 0,
                )
            )
        ).scalars()

        return {
            row.sku_id: days_until_eligible(
                decline_count=row.decline_count,
                last_declined_at=row.last_declined_on,
                as_of=as_of,
            )
            for row in rows
            if is_suppressed(
                decline_count=row.decline_count,
                last_declined_at=row.last_declined_on,
                as_of=as_of,
            )
        }
