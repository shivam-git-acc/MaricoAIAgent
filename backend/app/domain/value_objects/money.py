"""Money as integer paise.

Order values are money. Representing them as floats invites the classic
``0.1 + 0.2`` drift, and a read-back total that disagrees with the sum of its lines
by one paisa destroys retailer trust in the agent. All arithmetic is therefore
integer paise; rupees are a presentation concern only.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal


@dataclass(frozen=True, slots=True, order=True)
class Money:
    paise: int

    def __post_init__(self) -> None:
        if not isinstance(self.paise, int):
            raise TypeError("Money.paise must be an int (paise), not a float")

    # --- constructors -----------------------------------------------------
    @classmethod
    def from_rupees(cls, rupees: int | str | Decimal | float) -> Money:
        if isinstance(rupees, float):
            # Tolerated at the import boundary only; route through Decimal via str.
            rupees = str(rupees)
        d = Decimal(str(rupees)) * 100
        return cls(int(d.quantize(Decimal("1"), rounding=ROUND_HALF_UP)))

    @classmethod
    def zero(cls) -> Money:
        return cls(0)

    # --- arithmetic -------------------------------------------------------
    def __add__(self, other: Money) -> Money:
        return Money(self.paise + other.paise)

    def __sub__(self, other: Money) -> Money:
        return Money(self.paise - other.paise)

    def __mul__(self, qty: int) -> Money:
        if not isinstance(qty, int):
            raise TypeError("Money can only be multiplied by an integer unit count")
        return Money(self.paise * qty)

    __rmul__ = __mul__

    # --- presentation -----------------------------------------------------
    @property
    def rupees(self) -> Decimal:
        return (Decimal(self.paise) / 100).quantize(Decimal("0.01"))

    def __str__(self) -> str:
        return f"Rs {self.rupees:,.2f}"

    def to_display(self) -> str:
        """Whole rupees when exact -- Indian trade prices are whole-rupee in this data."""
        return f"Rs {self.paise // 100:,}" if self.paise % 100 == 0 else str(self)


def sum_money(items: list[Money]) -> Money:
    total = 0
    for m in items:
        total += m.paise
    return Money(total)
