from __future__ import annotations

from enum import StrEnum


class StockStatus(StrEnum):
    """Mirrors Distributor_Inventory.Stock_Status in the supplied workbook.

    In the dataset: 141 AVAILABLE, 43 LOW_STOCK (1-15 units), 16 OUT_OF_STOCK (0 units).
    """

    AVAILABLE = "AVAILABLE"
    LOW_STOCK = "LOW_STOCK"
    OUT_OF_STOCK = "OUT_OF_STOCK"
    UNKNOWN = "UNKNOWN"

    @property
    def is_orderable(self) -> bool:
        """OUT_OF_STOCK is a hard filter; UNKNOWN must never be claimed as available."""
        return self in {StockStatus.AVAILABLE, StockStatus.LOW_STOCK}

    @property
    def availability_score(self) -> float:
        return {
            StockStatus.AVAILABLE: 1.0,
            StockStatus.LOW_STOCK: 0.5,
            StockStatus.OUT_OF_STOCK: 0.0,
            StockStatus.UNKNOWN: 0.0,
        }[self]

    @classmethod
    def parse(cls, raw: str | None) -> StockStatus:
        if not raw:
            return cls.UNKNOWN
        key = raw.strip().lower().replace(" ", "_").replace("-", "_")
        return {
            "available": cls.AVAILABLE,
            "in_stock": cls.AVAILABLE,
            "low_stock": cls.LOW_STOCK,
            "low": cls.LOW_STOCK,
            "out_of_stock": cls.OUT_OF_STOCK,
            "oos": cls.OUT_OF_STOCK,
        }.get(key, cls.UNKNOWN)
