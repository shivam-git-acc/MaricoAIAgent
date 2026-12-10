"""Distributor inventory.

Every lookup is keyed on (distributor_id, sku_id). The service never accepts a SKU
without a distributor, because answering a stock question from the wrong distributor's
snapshot is worse than not answering it.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from app.application.ports.repositories import InventoryRepository
from app.clock import Clock
from app.config import Settings
from app.domain.entities import InventorySnapshot
from app.domain.enums import StockStatus
from app.domain.rules.order_rules import check_stock, max_orderable_units


@dataclass(frozen=True, slots=True)
class StockView:
    sku_id: str
    distributor_id: str
    available_units: int
    status: StockStatus
    max_orderable_units: int
    snapshot_date: str | None
    snapshot_age_days: int | None
    is_stale: bool
    note: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "sku_id": self.sku_id,
            "distributor_id": self.distributor_id,
            "available_units": self.available_units,
            "stock_status": self.status.value,
            "max_orderable_units": self.max_orderable_units,
            "snapshot_date": self.snapshot_date,
            "snapshot_age_days": self.snapshot_age_days,
            "availability_confirmed": not self.is_stale and self.status is not StockStatus.UNKNOWN,
            "note": self.note,
        }


class InventoryService:
    def __init__(
        self, inventory: InventoryRepository, clock: Clock, settings: Settings
    ) -> None:
        self._inventory = inventory
        self._clock = clock
        self._settings = settings

    @property
    def _max_age(self) -> int:
        return self._settings.stock_snapshot_max_age_days

    def _view(
        self, distributor_id: str, sku_id: str, snapshot: InventorySnapshot | None
    ) -> StockView:
        as_of = self._clock.as_of()
        if snapshot is None:
            return StockView(
                sku_id=sku_id, distributor_id=distributor_id, available_units=0,
                status=StockStatus.UNKNOWN, max_orderable_units=0, snapshot_date=None,
                snapshot_age_days=None, is_stale=True,
                note=(
                    f"no inventory record for {sku_id} at {distributor_id}; "
                    f"availability cannot be confirmed"
                ),
            )
        stale = snapshot.is_stale(as_of, self._max_age)
        note = None
        if stale:
            note = (
                f"snapshot is {snapshot.age_days(as_of)} days old; availability "
                f"cannot be confirmed"
            )
        elif snapshot.is_constrained:
            note = f"limited stock: {snapshot.available_stock_units} units remaining"
        elif snapshot.stock_status is StockStatus.OUT_OF_STOCK:
            note = "out of stock at this distributor"
        return StockView(
            sku_id=sku_id, distributor_id=distributor_id,
            available_units=snapshot.available_stock_units,
            status=snapshot.stock_status,
            max_orderable_units=max_orderable_units(
                snapshot, as_of=as_of, max_age_days=self._max_age
            ),
            snapshot_date=snapshot.last_updated.isoformat(),
            snapshot_age_days=snapshot.age_days(as_of),
            is_stale=stale, note=note,
        )

    async def get(self, distributor_id: str, sku_id: str) -> StockView:
        snapshot = await self._inventory.get(distributor_id, sku_id)
        return self._view(distributor_id, sku_id, snapshot)

    async def get_many(
        self, distributor_id: str, sku_ids: Sequence[str]
    ) -> dict[str, StockView]:
        snapshots = await self._inventory.get_many(distributor_id, sku_ids)
        return {
            sku_id: self._view(distributor_id, sku_id, snapshots.get(sku_id))
            for sku_id in sku_ids
        }

    async def snapshots_for(
        self, distributor_id: str, sku_ids: Sequence[str]
    ) -> dict[str, InventorySnapshot | None]:
        found = await self._inventory.get_many(distributor_id, sku_ids)
        return {sku_id: found.get(sku_id) for sku_id in sku_ids}

    async def require_available(
        self, distributor_id: str, sku_id: str, units: int, *, sku_display: str = ""
    ) -> InventorySnapshot:
        """Raise the specific stock error, or return the snapshot that permits it."""
        snapshot = await self._inventory.get(distributor_id, sku_id)
        check_stock(
            snapshot, units, as_of=self._clock.as_of(), max_age_days=self._max_age,
            sku_display=sku_display or sku_id,
        )
        assert snapshot is not None  # check_stock raises when it is None
        return snapshot
