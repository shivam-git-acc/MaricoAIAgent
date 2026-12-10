"""Order confirmation snapshot hash.

The confirmation gate is the single most important invariant in this system: an order
may be submitted only if the retailer explicitly confirmed *that exact order*. A
confirmation recorded as a bare boolean is worthless, because the cart can change
after it is set -- which is precisely Call_Scenarios CS04 (quantity changed from 10 to
15) and CS17 (retailer corrects the read-back).

So a confirmation is bound to a hash over the order's economically meaningful content:
every (sku, quantity, unit_price) triple plus the retailer and distributor. Change any
line and the hash changes, the stored confirmation no longer matches, and submission is
refused until the retailer confirms the new read-back.

The hash is deterministic and order-insensitive (lines are sorted), so re-reading the
same cart always yields the same value.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SnapshotHash:
    value: str

    def __post_init__(self) -> None:
        if len(self.value) != 32 or not all(c in "0123456789abcdef" for c in self.value):
            raise ValueError(f"malformed snapshot hash {self.value!r}")

    @classmethod
    def compute(
        cls,
        *,
        retailer_id: str,
        distributor_id: str,
        lines: Iterable[tuple[str, int, int]],
    ) -> SnapshotHash:
        """``lines`` are (sku_id, quantity_units, unit_price_paise) triples."""
        canonical = "|".join(
            f"{sku}:{qty}:{price}" for sku, qty, price in sorted(lines)
        )
        payload = f"{retailer_id}#{distributor_id}#{canonical}"
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()[:32]
        return cls(digest)

    @property
    def short(self) -> str:
        """Operator-facing form, shown next to the read-back in the console."""
        return self.value[:8]

    def __str__(self) -> str:
        return self.value
