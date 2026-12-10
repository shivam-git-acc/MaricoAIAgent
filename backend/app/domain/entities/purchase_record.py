"""Purchase history (a row of Purchase_History).

What this data is: distributor-to-retailer secondary sales -- what the retailer *bought
in*. What it is not: consumer sell-through, or what is on the retailer's shelf today.
That distinction governs how the agent may speak. It may say "you ordered 12 last
time"; it may not say "you must be running low" or "your shelf is empty".

In the supplied dataset there are exactly 10 rows per retailer and no duplicate
(retailer, SKU) pair, so a row is effectively that retailer's standing position on one
SKU rather than a transaction log.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class PurchaseRecord:
    transaction_id: str
    retailer_id: str
    sku_id: str
    order_date: dt.date
    last_order_quantity_units: int
    previous_order_quantity_units: int
    average_monthly_quantity_units: int
    days_since_last_order: int

    def due_ratio(self, purchase_frequency_days: int) -> float:
        """How far through the retailer's usual reorder interval they are.

        <0.70 not yet due | 0.70-1.00 approaching | 1.00-1.50 likely due | >1.50 overdue.

        Note on this dataset: 494 of 1000 rows land above 1.50, because frequencies are
        short (4-33 days) relative to days-since (7-45). A raw due score would therefore
        saturate for half the catalogue and destroy all ranking, which is why the
        scoring in recommendation_rules caps it at 1.50 and decays confidence beyond.
        """
        return self.days_since_last_order / max(purchase_frequency_days, 1)

    @property
    def quantity_trend(self) -> str:
        """Direction of the last two orders. Context for the conversation, never a
        claim about the retailer's stock position."""
        if self.last_order_quantity_units > self.previous_order_quantity_units:
            return "increasing"
        if self.last_order_quantity_units < self.previous_order_quantity_units:
            return "decreasing"
        return "steady"
