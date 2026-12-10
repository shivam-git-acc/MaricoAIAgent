"""Order aggregate.

Design rules this type enforces, rather than trusting callers to remember:

1. A line's unit price is always the catalogue billing price. ``add_line`` takes the
   price from the Product, never from an argument, so no caller -- and therefore no
   model-proposed tool call -- can inject a discounted price (Call_Scenarios CS08).
2. Quantities are stored in the product's own selling unit. Conversion happened earlier.
3. Any mutation recomputes ``snapshot_hash``, which silently invalidates a previously
   recorded confirmation (CS04, CS17).
4. A submitted order is immutable. Later conversation cannot reach back into it (CS17's
   stricter sibling: changing an order that is already placed).
5. The total is the sum of integer-paise line totals, so the read-back total always
   equals the sum of the lines the retailer heard.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field, replace

from app.domain.entities.product import Product
from app.domain.enums import OrderStatus
from app.domain.exceptions import (
    EmptyOrder,
    InvalidQuantity,
    OrderNotMutable,
)
from app.domain.value_objects import Money, Quantity, SnapshotHash, sum_money


@dataclass(frozen=True, slots=True)
class OrderLine:
    sku_id: str
    product_name: str
    pack_size: str
    quantity_units: int
    selling_unit: str
    unit_price: Money
    # How the retailer's spoken quantity became this unit count, e.g.
    # "VOLUME_TO_PACK:10 litre -> 10 x 1 litre pack". Carried so the read-back and the
    # audit trail can both explain the number.
    conversion_note: str | None = None

    @property
    def line_total(self) -> Money:
        return self.unit_price * self.quantity_units

    @property
    def display_name(self) -> str:
        return f"{self.product_name} {self.pack_size}"

    def readback_fragment(self) -> str:
        unit = self.selling_unit if self.quantity_units == 1 else (
            "pieces" if self.selling_unit == "piece"
            else "sachets" if self.selling_unit == "sachet"
            else f"{self.selling_unit}s"
        )
        return f"{self.display_name}: {self.quantity_units} {unit}"


@dataclass(frozen=True, slots=True)
class OrderConfirmation:
    """Proof that the retailer confirmed one specific version of the order."""

    snapshot_hash: SnapshotHash
    confirmed_at: dt.datetime
    source_message_id: str | None
    confirmed_text: str | None = None


@dataclass(slots=True)
class Order:
    order_id: str
    retailer_id: str
    distributor_id: str
    session_id: str | None
    status: OrderStatus = OrderStatus.DRAFT
    lines: list[OrderLine] = field(default_factory=list)
    confirmation: OrderConfirmation | None = None
    created_at: dt.datetime | None = None
    updated_at: dt.datetime | None = None
    confirmed_at: dt.datetime | None = None
    submitted_at: dt.datetime | None = None
    idempotency_key: str | None = None

    # --- derived ----------------------------------------------------------
    @property
    def subtotal(self) -> Money:
        return sum_money([line.line_total for line in self.lines])

    @property
    def total_units(self) -> int:
        return sum(line.quantity_units for line in self.lines)

    @property
    def is_empty(self) -> bool:
        return not self.lines

    @property
    def snapshot_hash(self) -> SnapshotHash:
        return SnapshotHash.compute(
            retailer_id=self.retailer_id,
            distributor_id=self.distributor_id,
            lines=[
                (line.sku_id, line.quantity_units, line.unit_price.paise)
                for line in self.lines
            ],
        )

    # Consent is live only in these states. DRAFT and PENDING_CONFIRMATION mean the
    # read-back has not been agreed yet; REQUIRES_REVIEW and CANCELLED mean an earlier
    # agreement was voided.
    _CONSENT_BEARING_STATUSES = frozenset({OrderStatus.CONFIRMED, OrderStatus.SUBMITTED})

    @property
    def has_valid_confirmation(self) -> bool:
        """True only if consent exists, matches the current lines, and is still live.

        The status check is not redundant with the hash check. Confirmation rows are
        kept in the database as an audit trail, so an order that was confirmed and then
        pushed to REQUIRES_REVIEW -- stock moved between confirmation and submission --
        still has a stored consent row whose hash matches its unchanged lines. Without
        this check, reloading that order would resurrect the consent, and a later retry
        could place an order the retailer had already been told was not placed.
        """
        if self.status not in self._CONSENT_BEARING_STATUSES:
            return False
        return (
            self.confirmation is not None
            and self.confirmation.snapshot_hash == self.snapshot_hash
        )

    def line_for(self, sku_id: str) -> OrderLine | None:
        return next((line for line in self.lines if line.sku_id == sku_id), None)

    # --- mutation ---------------------------------------------------------
    def _require_mutable(self) -> None:
        if not self.status.is_mutable:
            raise OrderNotMutable(
                f"order {self.order_id} is {self.status} and cannot be modified",
                order_id=self.order_id,
                status=str(self.status),
            )

    def _invalidate_confirmation(self) -> None:
        """Any change voids consent and drops the order back to DRAFT."""
        self.confirmation = None
        self.confirmed_at = None
        if self.status is OrderStatus.PENDING_CONFIRMATION:
            self.status = OrderStatus.DRAFT

    def add_line(
        self,
        product: Product,
        quantity: Quantity,
        *,
        conversion_note: str | None = None,
        replace_existing: bool = False,
    ) -> OrderLine:
        """Add or top up a line. Price comes from the catalogue, never from a caller."""
        self._require_mutable()
        existing = self.line_for(product.sku_id)
        if existing is not None:
            new_qty = quantity.units if replace_existing else existing.quantity_units + quantity.units
            return self.set_line_quantity(product.sku_id, Quantity(new_qty),
                                          conversion_note=conversion_note)
        line = OrderLine(
            sku_id=product.sku_id,
            product_name=product.product_name,
            pack_size=product.pack_size_raw,
            quantity_units=quantity.units,
            selling_unit=product.selling_unit,
            unit_price=product.price_for_order,
            conversion_note=conversion_note,
        )
        self.lines.append(line)
        self._invalidate_confirmation()
        return line

    def set_line_quantity(
        self, sku_id: str, quantity: Quantity, *, conversion_note: str | None = None
    ) -> OrderLine:
        self._require_mutable()
        idx = next((i for i, line in enumerate(self.lines) if line.sku_id == sku_id), None)
        if idx is None:
            raise InvalidQuantity(f"no line for {sku_id} in order {self.order_id}",
                                  sku_id=sku_id)
        updated = replace(
            self.lines[idx],
            quantity_units=quantity.units,
            conversion_note=conversion_note or self.lines[idx].conversion_note,
        )
        self.lines[idx] = updated
        self._invalidate_confirmation()
        return updated

    def remove_line(self, sku_id: str) -> bool:
        self._require_mutable()
        before = len(self.lines)
        self.lines = [line for line in self.lines if line.sku_id != sku_id]
        removed = len(self.lines) != before
        if removed:
            self._invalidate_confirmation()
        return removed

    # --- lifecycle --------------------------------------------------------
    def mark_pending_confirmation(self, *, now: dt.datetime) -> SnapshotHash:
        """Freeze a read-back snapshot. Returns the hash the retailer is consenting to."""
        self._require_mutable()
        if self.is_empty:
            raise EmptyOrder(f"order {self.order_id} has no lines to confirm",
                             order_id=self.order_id)
        self.status = OrderStatus.PENDING_CONFIRMATION
        self.updated_at = now
        return self.snapshot_hash

    def record_confirmation(
        self,
        *,
        snapshot_hash: SnapshotHash,
        now: dt.datetime,
        source_message_id: str | None = None,
        confirmed_text: str | None = None,
    ) -> None:
        """Accepts consent only for the order as it currently stands."""
        from app.domain.exceptions import ConfirmationStale

        if self.is_empty:
            raise EmptyOrder(order_id=self.order_id)
        current = self.snapshot_hash
        if snapshot_hash != current:
            raise ConfirmationStale(
                "the order changed after the read-back the retailer confirmed",
                order_id=self.order_id,
                confirmed_hash=snapshot_hash.value,
                current_hash=current.value,
            )
        self.confirmation = OrderConfirmation(
            snapshot_hash=current,
            confirmed_at=now,
            source_message_id=source_message_id,
            confirmed_text=confirmed_text,
        )
        self.status = OrderStatus.CONFIRMED
        self.confirmed_at = now
        self.updated_at = now

    def mark_submitted(self, *, now: dt.datetime) -> None:
        from app.domain.exceptions import ConfirmationRequired

        if not self.has_valid_confirmation:
            raise ConfirmationRequired(
                f"order {self.order_id} has no confirmation matching its current lines",
                order_id=self.order_id,
            )
        self.status = OrderStatus.SUBMITTED
        self.submitted_at = now
        self.updated_at = now

    def reopen_for_amendment(self, *, now: dt.datetime) -> None:
        """Re-open a CONFIRMED-but-not-yet-submitted order so it can be amended.

        A retailer who says "haan confirm" and then immediately "actually make it 20"
        must be able to. Without this door the order would be frozen between
        confirmation and submission and the agent would have to refuse a perfectly
        reasonable correction.

        It is an explicit, named transition rather than making CONFIRMED broadly
        mutable: consent is voided, the order returns to DRAFT, and a fresh read-back
        and confirmation are required. A SUBMITTED order is never re-openable -- that
        is an amendment, which is a new order.
        """
        if self.status is not OrderStatus.CONFIRMED:
            raise OrderNotMutable(
                f"only a CONFIRMED order can be re-opened; this one is {self.status}",
                order_id=self.order_id,
                status=str(self.status),
            )
        self.status = OrderStatus.DRAFT
        self.confirmation = None
        self.confirmed_at = None
        self.updated_at = now

    def mark_requires_review(self, *, now: dt.datetime, reason: str) -> None:
        """Stock moved between confirmation and submission; a human decides."""
        self.status = OrderStatus.REQUIRES_REVIEW
        self.confirmation = None
        self.confirmed_at = None
        self.updated_at = now

    def cancel(self, *, now: dt.datetime) -> None:
        if self.status.is_final:
            raise OrderNotMutable(order_id=self.order_id, status=str(self.status))
        self.status = OrderStatus.CANCELLED
        self.updated_at = now

    # --- presentation -----------------------------------------------------
    def readback_lines(self) -> list[str]:
        return [line.readback_fragment() for line in self.lines]
