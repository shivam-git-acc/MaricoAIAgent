"""Distributor inventory snapshot (a row of Distributor_Inventory).

Identity is the pair ``(distributor_id, sku_id)`` -- never the SKU alone. A retailer's
stock question must be answered against *their* mapped distributor; D005 being out of
Saffola Gold says nothing about D001.

Every row in the supplied workbook is stamped 2026-11-20, which is also the dataset's
internal today. Freshness is therefore judged against ``Clock.as_of()``, not the real
wall clock.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from app.domain.enums import StockStatus


@dataclass(frozen=True, slots=True)
class InventorySnapshot:
    distributor_id: str
    sku_id: str
    available_stock_units: int
    stock_status: StockStatus
    last_updated: dt.date

    def age_days(self, as_of: dt.date) -> int:
        return max((as_of - self.last_updated).days, 0)

    def is_stale(self, as_of: dt.date, max_age_days: int) -> bool:
        return self.age_days(as_of) > max_age_days

    @property
    def is_orderable(self) -> bool:
        return self.stock_status.is_orderable and self.available_stock_units > 0

    def can_fulfil(self, units: int) -> bool:
        return self.is_orderable and units <= self.available_stock_units

    @property
    def is_constrained(self) -> bool:
        """Low stock: orderable, but the agent should mention limited availability.
        43 of the 200 rows in this dataset, holding 1-15 units."""
        return self.stock_status is StockStatus.LOW_STOCK
