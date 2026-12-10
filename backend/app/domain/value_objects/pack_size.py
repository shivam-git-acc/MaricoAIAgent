"""Pack size parsing.

``Product_Master.Pack_Size`` is free text. The thirteen distinct values in the supplied
workbook are: 40 g, 50 ml, 100 g, 100 ml, 150 ml, 200 ml, 250 g, 340 g, 500 g, 500 ml,
1 kg, 1 litre, 5 litre.

Parsing these into a (magnitude, unit, dimension) triple is what makes it possible to
answer "is 10 litres of Saffola Gold ten packs or two packs?" from data rather than
from a guess. A pack size that cannot be parsed yields ``dimension = COUNT``, which
makes every volume/mass conversion involving it *refuse* rather than improvise.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum


class Dimension(StrEnum):
    VOLUME = "VOLUME"   # canonical base unit: millilitre
    MASS = "MASS"       # canonical base unit: gram
    COUNT = "COUNT"     # unparseable or dimensionless


_UNIT_TO_BASE: dict[str, tuple[Dimension, Decimal]] = {
    "ml": (Dimension.VOLUME, Decimal(1)),
    "millilitre": (Dimension.VOLUME, Decimal(1)),
    "milliliter": (Dimension.VOLUME, Decimal(1)),
    "l": (Dimension.VOLUME, Decimal(1000)),
    "lt": (Dimension.VOLUME, Decimal(1000)),
    "ltr": (Dimension.VOLUME, Decimal(1000)),
    "litre": (Dimension.VOLUME, Decimal(1000)),
    "litres": (Dimension.VOLUME, Decimal(1000)),
    "liter": (Dimension.VOLUME, Decimal(1000)),
    "liters": (Dimension.VOLUME, Decimal(1000)),
    "g": (Dimension.MASS, Decimal(1)),
    "gm": (Dimension.MASS, Decimal(1)),
    "gms": (Dimension.MASS, Decimal(1)),
    "gram": (Dimension.MASS, Decimal(1)),
    "grams": (Dimension.MASS, Decimal(1)),
    "kg": (Dimension.MASS, Decimal(1000)),
    "kilo": (Dimension.MASS, Decimal(1000)),
    "kilos": (Dimension.MASS, Decimal(1000)),
    "kilogram": (Dimension.MASS, Decimal(1000)),
}

_PACK_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([A-Za-z]+)\s*$")


@dataclass(frozen=True, slots=True)
class PackSize:
    """A parsed pack size, e.g. PackSize(Decimal('500'), 'ml', VOLUME, 500 ml base)."""

    raw: str
    magnitude: Decimal
    unit: str
    dimension: Dimension
    base_quantity: Decimal

    @classmethod
    def parse(cls, raw: str | None) -> PackSize:
        text = (raw or "").strip()
        m = _PACK_RE.match(text)
        if not m:
            return cls(raw=text, magnitude=Decimal(1), unit="", dimension=Dimension.COUNT,
                       base_quantity=Decimal(0))
        magnitude = Decimal(m.group(1))
        unit = m.group(2).lower()
        mapped = _UNIT_TO_BASE.get(unit)
        if mapped is None:
            return cls(raw=text, magnitude=magnitude, unit=unit, dimension=Dimension.COUNT,
                       base_quantity=Decimal(0))
        dimension, factor = mapped
        return cls(raw=text, magnitude=magnitude, unit=unit, dimension=dimension,
                   base_quantity=magnitude * factor)

    @property
    def is_measurable(self) -> bool:
        return self.dimension is not Dimension.COUNT and self.base_quantity > 0

    def packs_for_base_quantity(self, base_qty: Decimal) -> int | None:
        """How many of this pack make ``base_qty`` of the same dimension.

        Returns None when the division is not exact -- a retailer asking for 7 litres
        of a 5-litre pack gets a clarifying question, not 1.4 packs rounded to
        somebody's preference.
        """
        if not self.is_measurable or base_qty <= 0:
            return None
        quotient = base_qty / self.base_quantity
        if quotient != quotient.to_integral_value():
            return None
        return int(quotient)

    def __str__(self) -> str:
        return self.raw


# Selling units as they appear in Product_Master.Selling_Unit:
# "piece" (16 SKUs), "1-litre pack" (2), "5-litre pack" (1), "sachet" (1).
SELLING_UNIT_SYNONYMS: dict[str, tuple[str, ...]] = {
    "piece": ("piece", "pieces", "pc", "pcs", "nos", "unit", "units", "bottle", "bottles",
              "packet", "packets", "pack", "packs", "piece ", "dabba"),
    "sachet": ("sachet", "sachets", "pouch", "pouches", "satchet"),
    "1-litre pack": ("1-litre pack", "1 litre pack", "litre pack", "pack", "packs",
                     "bottle", "bottles", "tin", "tins"),
    "5-litre pack": ("5-litre pack", "5 litre pack", "jar", "jars", "tin", "tins",
                     "can", "cans"),
}

# Units a retailer may say that have NO defined conversion anywhere in the dataset.
# There is no box/carton/case configuration in Product_Master, so any quantity
# expressed in these must be clarified, never converted (Call_Scenarios CS07).
UNDEFINED_BULK_UNITS: frozenset[str] = frozenset({
    "box", "boxes", "carton", "cartons", "case", "cases", "crate", "crates",
    "peti", "petti", "dabba", "katta", "bori", "bag", "bags", "outer", "outers",
})
