"""SKU identity.

Product *name* is never sufficient identity in this catalogue: five of the twenty
names span multiple packs (Parachute Coconut Oil in 200 ml / 500 ml / 1 litre,
Saffola Gold in 1 / 5 litre, Saffola Oats in 500 g / 1 kg, Livon Serum in 50 /
100 ml, Nihar Coconut Oil in 200 / 500 ml). Only SKU_ID is identity.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_SKU_RE = re.compile(r"^P\d{3}$")


@dataclass(frozen=True, slots=True, order=True)
class SkuId:
    value: str

    def __post_init__(self) -> None:
        if not _SKU_RE.match(self.value):
            raise ValueError(f"invalid SKU id {self.value!r}; expected form P001")

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True, slots=True, order=True)
class RetailerId:
    value: str

    def __post_init__(self) -> None:
        if not re.match(r"^R\d{3}$", self.value):
            raise ValueError(f"invalid retailer id {self.value!r}; expected form R001")

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True, slots=True, order=True)
class DistributorId:
    value: str

    def __post_init__(self) -> None:
        if not re.match(r"^D\d{3}$", self.value):
            raise ValueError(f"invalid distributor id {self.value!r}; expected form D001")

    def __str__(self) -> str:
        return self.value
