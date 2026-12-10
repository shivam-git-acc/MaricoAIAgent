"""Quantity in canonical selling units.

Every order line stores its quantity in the product's own ``Selling_Unit`` -- pieces
for 16 SKUs, 1-litre packs for two, 5-litre packs for one, sachets for one. Anything
a retailer says in another unit is converted by UnitResolver *before* a Quantity
exists, or the request is refused. By the time a Quantity is constructed the unit
question is already settled.
"""

from __future__ import annotations

from dataclasses import dataclass

MAX_LINE_UNITS = 10_000  # sanity ceiling; real limits come from stock and MOQ


@dataclass(frozen=True, slots=True, order=True)
class Quantity:
    units: int

    def __post_init__(self) -> None:
        if not isinstance(self.units, int) or isinstance(self.units, bool):
            raise TypeError(f"quantity must be a whole number of units, got {self.units!r}")
        if self.units <= 0:
            raise ValueError(f"quantity must be positive, got {self.units}")
        if self.units > MAX_LINE_UNITS:
            raise ValueError(f"quantity {self.units} exceeds the sanity ceiling "
                             f"of {MAX_LINE_UNITS} units per line")

    def __add__(self, other: Quantity) -> Quantity:
        return Quantity(self.units + other.units)

    def __int__(self) -> int:
        return self.units

    def __str__(self) -> str:
        return str(self.units)
