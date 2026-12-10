"""Order submission port (the distributor OMS boundary).

In the prototype this persists to the local ``orders`` table, standing in for a
distributor order-management system. The port exists because the one rule that matters
here does not change with the implementation: the agent may tell the retailer their
order is placed only after this returns a success with an order reference.

Submission takes an idempotency key. A retried submit must not create a second order --
a duplicate order is a real financial event for the retailer.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from app.domain.entities import Order


@dataclass(frozen=True, slots=True)
class SubmissionResult:
    success: bool
    external_order_id: str | None = None
    status: str = "SUBMITTED"
    message: str | None = None
    was_duplicate: bool = False


class OrderSubmissionPort(Protocol):
    async def submit(self, order: Order, *, idempotency_key: str) -> SubmissionResult: ...
