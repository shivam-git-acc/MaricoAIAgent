"""Repositories for the imported master data: retailers, products, history, inventory."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.entities import (
    DncAuditEntry,
    InventorySnapshot,
    Product,
    PurchaseRecord,
    Retailer,
    RetailerPreferences,
)
from app.infrastructure.db import models
from app.infrastructure.db.repositories import mappers


class SqlProductRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._cache: list[Product] | None = None

    async def get(self, sku_id: str) -> Product | None:
        row = await self._session.get(models.ProductRow, sku_id)
        return mappers.to_product(row) if row else None

    async def get_many(self, sku_ids: Sequence[str]) -> dict[str, Product]:
        if not sku_ids:
            return {}
        rows = await self._session.scalars(
            select(models.ProductRow).where(models.ProductRow.sku_id.in_(list(sku_ids)))
        )
        return {row.sku_id: mappers.to_product(row) for row in rows}

    async def all(self) -> Sequence[Product]:
        """The catalogue is 20 rows and immutable at runtime; cached per request."""
        if self._cache is None:
            rows = await self._session.scalars(
                select(models.ProductRow).order_by(models.ProductRow.sku_id)
            )
            self._cache = [mappers.to_product(row) for row in rows]
        return self._cache

    async def search(
        self, *, query: str | None = None, brand: str | None = None,
        category: str | None = None, pack_size: str | None = None, limit: int = 50,
    ) -> Sequence[Product]:
        statement = select(models.ProductRow)
        if query:
            pattern = f"%{query.strip()}%"
            statement = statement.where(or_(
                models.ProductRow.product_name.ilike(pattern),
                models.ProductRow.brand.ilike(pattern),
                models.ProductRow.category.ilike(pattern),
                models.ProductRow.sku_id.ilike(pattern),
            ))
        if brand:
            statement = statement.where(models.ProductRow.brand.ilike(brand.strip()))
        if category:
            statement = statement.where(models.ProductRow.category.ilike(category.strip()))
        if pack_size:
            statement = statement.where(
                models.ProductRow.pack_size.ilike(f"%{pack_size.strip()}%")
            )
        statement = statement.order_by(models.ProductRow.sku_id).limit(limit)
        rows = await self._session.scalars(statement)
        return [mappers.to_product(row) for row in rows]


class SqlRetailerRepository:
    def __init__(self, session: AsyncSession, products: SqlProductRepository) -> None:
        self._session = session
        self._products = products

    async def get(self, retailer_id: str) -> Retailer | None:
        row = await self._session.get(models.RetailerRow, retailer_id)
        return mappers.to_retailer(row) if row else None

    async def get_preferences(self, retailer_id: str) -> RetailerPreferences | None:
        row = await self._session.get(models.PreferenceRow, retailer_id)
        if row is None:
            return None
        catalogue = list(await self._products.all())
        return mappers.to_preferences(row, catalogue)

    def _search_statement(
        self, query: str | None, include_dnc: bool,
        *, language: str | None = None, city: str | None = None,
    ):
        statement = (
            select(models.RetailerRow, models.PreferenceRow)
            .outerjoin(
                models.PreferenceRow,
                models.PreferenceRow.retailer_id == models.RetailerRow.retailer_id,
            )
        )
        if query:
            pattern = f"%{query.strip()}%"
            statement = statement.where(or_(
                models.RetailerRow.name.ilike(pattern),
                models.RetailerRow.city.ilike(pattern),
                models.RetailerRow.state.ilike(pattern),
                models.RetailerRow.retailer_id.ilike(pattern),
                models.RetailerRow.preferred_language.ilike(pattern),
                models.RetailerRow.distributor_id.ilike(pattern),
            ))
        if language:
            statement = statement.where(
                models.RetailerRow.preferred_language.ilike(language.strip())
            )
        if city:
            statement = statement.where(models.RetailerRow.city.ilike(city.strip()))
        if not include_dnc:
            statement = statement.where(
                or_(models.PreferenceRow.do_not_call.is_(False),
                    models.PreferenceRow.do_not_call.is_(None))
            )
        return statement

    async def search(
        self, *, query: str | None = None, include_dnc: bool = True,
        language: str | None = None, city: str | None = None,
        limit: int = 100, offset: int = 0,
    ) -> Sequence[tuple[Retailer, RetailerPreferences | None]]:
        statement = (
            self._search_statement(query, include_dnc, language=language, city=city)
            .order_by(models.RetailerRow.retailer_id)
            .limit(limit).offset(offset)
        )
        catalogue = list(await self._products.all())
        result = await self._session.execute(statement)
        return [
            (
                mappers.to_retailer(retailer_row),
                mappers.to_preferences(pref_row, catalogue) if pref_row else None,
            )
            for retailer_row, pref_row in result.all()
        ]

    async def count(
        self, *, query: str | None = None, include_dnc: bool = True,
        language: str | None = None, city: str | None = None,
    ) -> int:
        statement = self._search_statement(
            query, include_dnc, language=language, city=city
        )
        total = await self._session.scalar(
            select(func.count()).select_from(statement.subquery())
        )
        return int(total or 0)

    async def set_do_not_call(
        self, retailer_id: str, value: bool, *, audit: DncAuditEntry
    ) -> bool:
        """Write the flag and its audit entry together.

        Suppressing a retailer is effectively irreversible from their point of view, so
        the audit row is not optional: it records who asked, in which session, and what
        the previous value was.
        """
        row = await self._session.get(models.PreferenceRow, retailer_id)
        if row is None:
            return False
        row.do_not_call = value
        self._session.add(models.DncAuditRow(
            entry_id=audit.entry_id,
            retailer_id=retailer_id,
            session_id=audit.session_id,
            previous_value=audit.previous_value,
            new_value=value,
            source=audit.source,
            note=audit.note,
        ))
        await self._session.flush()
        return True


class SqlPurchaseHistoryRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def for_retailer(self, retailer_id: str) -> Sequence[PurchaseRecord]:
        rows = await self._session.scalars(
            select(models.PurchaseHistoryRow)
            .where(models.PurchaseHistoryRow.retailer_id == retailer_id)
            .order_by(models.PurchaseHistoryRow.sku_id)
        )
        return [mappers.to_purchase_record(row) for row in rows]

    async def for_retailer_sku(
        self, retailer_id: str, sku_id: str
    ) -> PurchaseRecord | None:
        row = await self._session.scalar(
            select(models.PurchaseHistoryRow).where(
                models.PurchaseHistoryRow.retailer_id == retailer_id,
                models.PurchaseHistoryRow.sku_id == sku_id,
            )
        )
        return mappers.to_purchase_record(row) if row else None

    async def retailer_count(self) -> int:
        """How many retailers the book holds. The denominator for peer adoption: the
        most-stocked SKU's buyer count would make that SKU 100% adopted by definition.
        """
        return int(
            await self._session.scalar(
                select(func.count(func.distinct(
                    models.PurchaseHistoryRow.retailer_id
                )))
            ) or 0
        )

    async def demand_by_sku(self) -> dict[str, tuple[int, float]]:
        """How many retailers buy each SKU, and their mean monthly offtake.

        Aggregated in the database over all 1,000 history rows rather than loaded and
        counted in Python: it is one grouped scan, and it is the only honest basis for
        telling a retailer that something is selling well elsewhere. Nothing here is
        specific to the retailer on the call, so it is the same answer for everyone --
        which is what makes it a statement about the market rather than about them.
        """
        rows = await self._session.execute(
            select(
                models.PurchaseHistoryRow.sku_id,
                func.count(func.distinct(models.PurchaseHistoryRow.retailer_id)),
                func.avg(models.PurchaseHistoryRow.average_monthly_quantity_units),
            ).group_by(models.PurchaseHistoryRow.sku_id)
        )
        return {
            sku_id: (int(retailers), float(mean or 0.0))
            for sku_id, retailers, mean in rows
        }


class SqlInventoryRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, distributor_id: str, sku_id: str) -> InventorySnapshot | None:
        """Keyed on the pair. A SKU-only lookup would answer with some other
        distributor's stock, which is worse than answering "I cannot confirm"."""
        row = await self._session.scalar(
            select(models.InventoryRow).where(
                models.InventoryRow.distributor_id == distributor_id,
                models.InventoryRow.sku_id == sku_id,
            )
        )
        return mappers.to_inventory(row) if row else None

    async def get_many(
        self, distributor_id: str, sku_ids: Sequence[str]
    ) -> dict[str, InventorySnapshot]:
        if not sku_ids:
            return {}
        rows = await self._session.scalars(
            select(models.InventoryRow).where(
                models.InventoryRow.distributor_id == distributor_id,
                models.InventoryRow.sku_id.in_(list(sku_ids)),
            )
        )
        return {row.sku_id: mappers.to_inventory(row) for row in rows}

    async def for_distributor(self, distributor_id: str) -> Sequence[InventorySnapshot]:
        rows = await self._session.scalars(
            select(models.InventoryRow)
            .where(models.InventoryRow.distributor_id == distributor_id)
            .order_by(models.InventoryRow.sku_id)
        )
        return [mappers.to_inventory(row) for row in rows]
