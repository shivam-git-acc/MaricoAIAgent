"""Draft cart and order lifecycle.

This service owns the gate the whole system exists to protect: an order reaches a
distributor only if the retailer explicitly confirmed that exact order, and only after
stock has been revalidated at the moment of submission.

The sequence is deliberately rigid:

    add/update lines  ->  request_confirmation (freezes a snapshot hash and re-validates)
                      ->  confirm (binds consent to that hash)
                      ->  submit (re-validates stock again, then persists)

Any line change recomputes the hash, which invalidates the stored consent and forces a
fresh read-back. Stock is checked twice on purpose: once so the read-back the retailer
hears is true, and once at submission because the first check is a snapshot and
snapshots go stale.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Protocol

from app.application.ports.order_submission_port import (
    OrderSubmissionPort,
    SubmissionResult,
)
from app.application.ports.repositories import OrderRepository
from app.application.services.inventory_service import InventoryService
from app.application.services.product_catalog_service import ProductCatalogService
from app.clock import Clock
from app.config import Settings
from app.domain.entities import Order, OrderLine
from app.domain.enums import OrderStatus
from app.domain.exceptions import (
    AmbiguousProduct,
    ConfirmationRequired,
    ConfirmationStale,
    EmptyOrder,
    LineNotInOrder,
    OrderNotFound,
    OrderNotMutable,
    OrderSubmissionFailed,
)
from app.domain.rules.order_rules import OrderValidation, check_moq, validate_order
from app.domain.rules.quantity_parser import (
    MEASUREMENT_UNITS,
    HistoryAnchor,
    QuantityParse,
    QuantityParseKind,
)
from app.domain.rules.unit_resolver import ConversionRule, UnitResolution, resolve_units
from app.domain.value_objects import Money, Quantity, SnapshotHash


# Unit-resolver rules that mean "several packs of this product could be meant".
_PACK_CHOICE_RULES = frozenset({
    ConversionRule.MULTIPLE_PACKS_MATCH,
    ConversionRule.NO_UNIT_STATED,
})


@dataclass(frozen=True, slots=True)
class LineChange:
    """Outcome of trying to put something in the cart.

    Not every attempt succeeds, and the unsuccessful outcomes are the interesting ones:
    ``question`` carries what to ask when the request was underdetermined, which is how
    the ambiguity scenarios are handled without the model inventing a SKU or a count.
    """

    ok: bool
    order: Order | None = None
    line: OrderLine | None = None
    question: str | None = None
    error_code: str | None = None
    message: str | None = None
    conversion_note: str | None = None
    candidates: tuple[dict[str, Any], ...] = ()
    available_units: int | None = None
    # The product the refusal is about, when one was identified. Carried so the agent
    # can name it instead of saying "that product", which on a call sounds like it has
    # lost track of the conversation, and so a bare "13 kar do" on the next turn can be
    # resolved to the line that was actually refused rather than to whatever happens to
    # be in the cart.
    display_name: str | None = None
    sku_id: str | None = None
    # When the quantity came from the retailer's own history rather than from their
    # words, these say which anchor was applied and what it was applied to. Structured
    # rather than prose, so the agent can say it in the retailer's language instead of
    # reading an English note aloud in the middle of a Hindi sentence.
    quantity_anchor: str | None = None
    anchor_base_units: int | None = None



# --- quantities anchored on the retailer's own history -------------------------
# "Pichhli baar jitna bhej do" is one of the commonest things a retailer says, and it
# is a precise instruction, not a vague one: the number exists, in their own purchase
# record. Resolving it here -- and naming the number in the conversion note so the
# agent repeats it aloud -- means the retailer hears "last time you took 12, shall I
# put down 12" rather than being asked a question they have already answered.


class HistoryQuantities(Protocol):
    """The retailer's own past quantities for one SKU."""

    def last_order_units(self, sku_id: str) -> int | None: ...
    def previous_order_units(self, sku_id: str) -> int | None: ...
    def average_monthly_units(self, sku_id: str) -> int | None: ...


def _quantity_from_history(
    anchor: HistoryAnchor, history: HistoryQuantities | None, sku_id: str
) -> tuple[int | None, str | None, int | None]:
    """Returns (quantity, note for the log, the figure it was derived from)."""
    if history is None:
        return None, None, None

    last = history.last_order_units(sku_id)
    monthly = history.average_monthly_units(sku_id)

    if anchor is HistoryAnchor.SAME_AS_LAST and last:
        return last, f"same as the last order ({last})", last
    if anchor is HistoryAnchor.DOUBLE_LAST and last:
        return last * 2, f"double the last order ({last} to {last * 2})", last
    if anchor is HistoryAnchor.MONTHLY_AVERAGE and monthly:
        return monthly, f"their usual monthly quantity ({monthly})", monthly
    if anchor in (HistoryAnchor.MORE_THAN_LAST, HistoryAnchor.LESS_THAN_LAST):
        # Direction without magnitude. Rounding "a bit more than last time" up by a
        # quarter would be the system inventing a quantity, so it does not.
        return None, None, last
    return (last, f"same as the last order ({last})", last) if last else (None, None, None)


@dataclass(frozen=True, slots=True)
class ConfirmationRequest:
    """The frozen read-back the retailer is asked to approve."""

    order: Order
    snapshot_hash: str
    readback_lines: tuple[str, ...]
    subtotal_display: str
    validation: OrderValidation

    def to_dict(self) -> dict[str, Any]:
        return {
            "order_id": self.order.order_id,
            "snapshot_hash": self.snapshot_hash,
            "snapshot_hash_short": self.snapshot_hash[:8],
            "readback_lines": list(self.readback_lines),
            "subtotal_inr": self.subtotal_display,
            "subtotal_paise": self.order.subtotal.paise,
            "line_count": len(self.order.lines),
            "total_units": self.order.total_units,
            "validation_ok": self.validation.ok,
            "blocking_codes": list(self.validation.blocking_codes),
        }


class OrderService:
    def __init__(
        self,
        orders: OrderRepository,
        catalog: ProductCatalogService,
        inventory: InventoryService,
        submission: OrderSubmissionPort,
        clock: Clock,
        settings: Settings,
    ) -> None:
        self._orders = orders
        self._catalog = catalog
        self._inventory = inventory
        self._submission = submission
        self._clock = clock
        self._settings = settings

    # --- retrieval --------------------------------------------------------
    async def get(self, order_id: str) -> Order:
        order = await self._orders.get(order_id)
        if order is None:
            raise OrderNotFound(f"no order {order_id!r}", order_id=order_id)
        return order

    async def get_or_create_draft(
        self, *, session_id: str, retailer_id: str, distributor_id: str
    ) -> Order:
        existing = await self._orders.active_draft_for_session(session_id)
        if existing is not None:
            return existing
        order = Order(
            order_id=f"ord_{uuid.uuid4().hex[:12]}",
            retailer_id=retailer_id,
            distributor_id=distributor_id,
            session_id=session_id,
            status=OrderStatus.DRAFT,
            created_at=self._clock.now(),
            updated_at=self._clock.now(),
        )
        return await self._orders.save(order)

    # --- line editing -----------------------------------------------------
    async def add_item(
        self,
        order: Order,
        *,
        sku_id: str | None = None,
        product_text: str | None = None,
        quantity: int | None = None,
        unit: str | None = None,
        quantity_parse: QuantityParse | None = None,
        replace_existing: bool = False,
        history: HistoryQuantities | None = None,
    ) -> LineChange:
        """Resolve product, unit and quantity, then add the line -- or ask a question.

        Resolution happens in that order because each step can fail for a different
        reason, and the retailer deserves the specific question rather than a generic
        "I didn't understand that".

        ``history`` supplies this retailer's own past quantities, and is needed only
        when the retailer anchors the quantity on them -- "pichhli baar jitna", "same
        as last time", "double kar dijiye". It is passed in rather than injected
        because the SKU is not known until the product has been resolved, which is
        several steps after the words were parsed.
        """
        if not order.status.is_mutable:
            if order.status is OrderStatus.CONFIRMED:
                # They confirmed and then changed their mind. Re-open rather than
                # refuse, then require a fresh read-back.
                order.reopen_for_amendment(now=self._clock.now())
            else:
                raise OrderNotMutable(order_id=order.order_id, status=str(order.status))

        # --- quantity ------------------------------------------------------
        count = quantity
        unit_token = unit
        anchor: HistoryAnchor | None = None
        anchor_base: int | None = None
        conversion_prefix = ""
        product_ambiguous = False
        product_question: str | None = None
        stated_pack: str | None = None
        if quantity_parse is not None:
            if quantity_parse.kind is QuantityParseKind.AMBIGUOUS:
                return LineChange(
                    ok=False, order=order, error_code="AMBIGUOUS_QUANTITY",
                    question=quantity_parse.clarification
                    or "How many units would you like exactly?",
                )
            if quantity_parse.kind is QuantityParseKind.HISTORY_REFERENCE:
                # "Same as last time" is a quantity, not a failure to state one -- it is
                # how a retailer who orders every five days actually speaks. It cannot be
                # resolved yet, though: it needs the SKU, which is resolved below. So the
                # anchor is carried forward and applied once the product is known.
                anchor = quantity_parse.history_anchor
                count = None
            if quantity_parse.kind is QuantityParseKind.NONE:
                return LineChange(
                    ok=False, order=order, error_code="AMBIGUOUS_QUANTITY",
                    question="How many units would you like?",
                )
            if anchor is None:
                count = quantity_parse.count
            unit_token = unit or quantity_parse.unit_token
            if quantity_parse.multiplier_token:
                conversion_prefix = f"{'; '.join(quantity_parse.notes)}; "

        if anchor is None and (count is None or count <= 0):
            return LineChange(
                ok=False, order=order, error_code="INVALID_QUANTITY",
                question="How many units would you like?",
            )

        # --- product -------------------------------------------------------
        if sku_id:
            product = await self._catalog.get(sku_id)
            candidates = [product]
        elif product_text:
            resolution = await self._catalog.resolve(product_text, pack_hint=unit_token)
            if resolution.is_unknown:
                return LineChange(
                    ok=False, order=order, error_code="PRODUCT_NOT_FOUND",
                    question=resolution.question,
                )
            candidates = (
                [resolution.resolved] if resolution.is_resolved
                else list(resolution.candidates)
            )
            # Remember *why* there are several candidates. If the retailer's words did
            # not identify a pack, the unresolvable thing is the product, and the caller
            # should be told that rather than being handed a unit-conversion rule name.
            product_ambiguous = resolution.is_ambiguous
            product_question = resolution.question
            stated_pack = resolution.stated_pack
        else:
            return LineChange(
                ok=False, order=order, error_code="PRODUCT_NOT_FOUND",
                question="Which product would you like?",
            )

        # --- a quantity anchored on their own history ----------------------
        if anchor is not None:
            if len(candidates) != 1:
                # "Same as last time" of *which* pack? The history is per SKU, so the
                # product has to be settled before the quantity can be.
                return LineChange(
                    ok=False, order=order,
                    error_code="AMBIGUOUS_PRODUCT",
                    question=product_question or "Which pack did you mean?",
                    candidates=tuple(
                        {"sku_id": item.sku_id, "display_name": item.display_name,
                         "units": None, "pack_size": item.pack_size_raw}
                        for item in candidates
                    ),
                )
            product = candidates[0]
            count, anchor_note, anchor_base = _quantity_from_history(
                anchor, history, product.sku_id
            )
            if count is None:
                # No past order for this SKU, so there is nothing to be "the same as".
                # Ask for a number rather than guessing one.
                return LineChange(
                    ok=False, order=order, error_code="QUANTITY_NEEDS_HISTORY",
                    display_name=product.display_name, sku_id=product.sku_id,
                    message=(
                        f"quantity anchored on history ({anchor.value}) but no past "
                        f"order exists for {product.sku_id}"
                    ),
                    question=(
                        f"I do not have a previous order for {product.display_name} to "
                        f"go by. How many would you like?"
                    ),
                )
            # The retailer never said a number, so the agent has to say it back. The
            # note is what makes that sentence truthful rather than approximate.
            conversion_prefix = f"{anchor_note}; " if anchor_note else conversion_prefix
            unit_token = None

        # Widen to the whole pack family so a measured quantity can be converted --
        # "10 litre Saffola Gold" has to be able to become ten 1-litre packs.
        #
        # Only for a measurement, and only when the retailer did not name a pack. A
        # countable unit needs no conversion, and widening after they said "500 ml ka
        # 12 piece" would throw away the pack they just specified and ask them for it
        # again.
        if (
            len(candidates) == 1
            and unit_token
            and unit_token.lower() in MEASUREMENT_UNITS
            and not stated_pack
            and not sku_id
        ):
            family = await self._catalog.family_for(candidates[0])
            if len(family) > 1:
                candidates = family

        # --- unit conversion -----------------------------------------------
        resolution = resolve_units(
            count=count, unit_token=unit_token, candidates=candidates
        )
        if resolution.outcome is not UnitResolution.RESOLVED:
            # A pack-selection failure on a name that was already ambiguous is a
            # product ambiguity, reported with the domain's own code so that callers
            # need not know the unit resolver's internal rule names.
            code = resolution.rule.value
            question = resolution.question
            if product_ambiguous and resolution.rule in _PACK_CHOICE_RULES:
                code = "AMBIGUOUS_PRODUCT"
                question = product_question or resolution.question
            return LineChange(
                ok=False, order=order, error_code=code,
                question=question,
                candidates=tuple(
                    {"sku_id": alt.sku_id, "display_name": alt.display_name,
                     "units": alt.units, "pack_size": alt.pack_size}
                    for alt in resolution.alternatives
                ),
            )

        assert resolution.sku_id is not None and resolution.units is not None
        product = await self._catalog.get(resolution.sku_id)
        units = resolution.units

        # --- MOQ and stock -------------------------------------------------
        try:
            check_moq(product, units)
        except Exception as error:
            from app.domain.exceptions import MaricoError

            code = error.code if isinstance(error, MaricoError) else "MOQ_NOT_SATISFIED"
            return LineChange(
                ok=False, order=order, error_code=code, message=str(error),
                display_name=product.display_name,
                sku_id=product.sku_id,
                question=(
                    f"The minimum order for {product.display_name} is "
                    f"{product.moq_units}. Shall I put that down?"
                ),
            )

        existing_line = order.line_for(product.sku_id)
        prospective = (
            units if (replace_existing or existing_line is None)
            else existing_line.quantity_units + units
        )
        stock = await self._inventory.get(order.distributor_id, product.sku_id)

        if stock.status.value == "OUT_OF_STOCK":
            return LineChange(
                ok=False, order=order, error_code="PRODUCT_OUT_OF_STOCK",
                display_name=product.display_name,
                sku_id=product.sku_id,
                available_units=0,
                # message is for the log and the operator; question is what may be
                # said on the call. The distributor code belongs in the former only --
                # reading "D005" out to a retailer is meaningless to them.
                message=(
                    f"{product.display_name} is out of stock at "
                    f"{order.distributor_id}"
                ),
                question=(
                    f"{product.display_name} is out of stock with your distributor "
                    f"right now. Shall I note it for the next delivery, or would you "
                    f"like something else?"
                ),
            )
        if stock.is_stale or stock.status.value == "UNKNOWN":
            return LineChange(
                ok=False, order=order, error_code="INVENTORY_UNAVAILABLE",
                display_name=product.display_name,
                sku_id=product.sku_id,
                message=stock.note,
                question=None,
            )
        if prospective > stock.max_orderable_units:
            # Report the true number and let the retailer decide. Never trim silently.
            return LineChange(
                ok=False, order=order, error_code="INSUFFICIENT_STOCK",
                display_name=product.display_name,
                sku_id=product.sku_id,
                available_units=stock.max_orderable_units,
                quantity_anchor=anchor.value if anchor else None,
                anchor_base_units=anchor_base,
                message=(
                    f"only {stock.max_orderable_units} "
                    f"{product.unit_label(stock.max_orderable_units)} of "
                    f"{product.display_name} are available at "
                    f"{order.distributor_id}"
                ),
                question=(
                    f"I can only confirm {stock.max_orderable_units} "
                    f"{product.unit_label(stock.max_orderable_units)} of "
                    f"{product.display_name} right now. Shall I put down "
                    f"{stock.max_orderable_units}, or would you like to change it?"
                ),
            )

        note = (conversion_prefix + (resolution.note or "")).strip("; ") or None
        line = order.add_line(
            product, Quantity(units), conversion_note=note,
            replace_existing=replace_existing,
        )
        saved = await self._orders.save(order)
        return LineChange(
            ok=True, order=saved, line=saved.line_for(product.sku_id) or line,
            conversion_note=note,
            available_units=stock.max_orderable_units,
            quantity_anchor=anchor.value if anchor else None,
            anchor_base_units=anchor_base,
        )

    async def update_item(
        self, order: Order, sku_id: str, quantity: int, *, unit: str | None = None
    ) -> LineChange:
        """Change a line to an absolute quantity. "Make it 15" means 15, never 15 more."""
        if order.line_for(sku_id) is None:
            raise LineNotInOrder(
                f"{sku_id} is not in this order",
                sku_id=sku_id,
                order_id=order.order_id,
                order_sku_ids=[line.sku_id for line in order.lines],
            )
        return await self.add_item(
            order, sku_id=sku_id, quantity=quantity, unit=unit, replace_existing=True
        )

    async def remove_item(self, order: Order, sku_id: str) -> Order:
        if not order.status.is_mutable:
            if order.status is OrderStatus.CONFIRMED:
                order.reopen_for_amendment(now=self._clock.now())
            else:
                raise OrderNotMutable(order_id=order.order_id, status=str(order.status))
        order.remove_line(sku_id)
        return await self._orders.save(order)

    # --- validation -------------------------------------------------------
    async def validate(self, order: Order) -> OrderValidation:
        sku_ids = [line.sku_id for line in order.lines]
        products = await self._catalog.get_many(sku_ids)
        snapshots = await self._inventory.snapshots_for(order.distributor_id, sku_ids)
        return validate_order(
            order, products=products, snapshots=snapshots,
            as_of=self._clock.as_of(),
            max_age_days=self._settings.stock_snapshot_max_age_days,
        )

    # --- confirmation -----------------------------------------------------
    async def request_confirmation(self, order: Order) -> ConfirmationRequest:
        """Freeze a read-back snapshot after re-validating every line.

        Validation runs *before* the read-back so the retailer is never asked to
        confirm something that cannot be fulfilled.
        """
        if order.is_empty:
            raise EmptyOrder(order_id=order.order_id)

        validation = await self.validate(order)
        if not validation.ok:
            failures = ", ".join(
                f"{line.sku_id}: {line.error_code}" for line in validation.failed_lines
            )
            raise ConfirmationRequired(
                f"order {order.order_id} cannot be read back for confirmation while "
                f"lines are invalid ({failures})",
                order_id=order.order_id,
                blocking_codes=list(validation.blocking_codes),
            )

        snapshot = order.mark_pending_confirmation(now=self._clock.now())
        saved = await self._orders.save(order)
        return ConfirmationRequest(
            order=saved,
            snapshot_hash=snapshot.value,
            readback_lines=tuple(saved.readback_lines()),
            subtotal_display=saved.subtotal.to_display(),
            validation=validation,
        )

    async def confirm(
        self,
        order: Order,
        *,
        snapshot_hash: str,
        source_message_id: str | None = None,
        confirmed_text: str | None = None,
    ) -> Order:
        """Record consent for one exact version of the order.

        The hash is supplied by the caller and checked against the order's current
        content, so a confirmation captured against an earlier read-back cannot be
        replayed after the cart has moved.
        """
        if order.is_empty:
            raise EmptyOrder(order_id=order.order_id)
        current = order.snapshot_hash
        if snapshot_hash != current.value:
            raise ConfirmationStale(
                "the order changed after the read-back the retailer confirmed",
                order_id=order.order_id,
                confirmed_hash=snapshot_hash,
                current_hash=current.value,
            )

        now = self._clock.now()
        order.record_confirmation(
            snapshot_hash=current, now=now,
            source_message_id=source_message_id, confirmed_text=confirmed_text,
        )
        await self._orders.record_confirmation(
            order.order_id, current.value, source_message_id=source_message_id,
            confirmed_text=confirmed_text, confirmed_at=now,
        )
        return await self._orders.save(order)

    # --- submission -------------------------------------------------------
    async def submit(
        self, order: Order, *, idempotency_key: str | None = None
    ) -> tuple[Order, SubmissionResult]:
        """Submit a confirmed order after a final stock check.

        Three guards, in order: consent must exist and match; stock must still permit
        every line; and only then does anything persist. If stock moved after
        confirmation the order goes to REQUIRES_REVIEW with consent voided -- the agent
        must tell the retailer it was not placed and read back the revised position.
        """
        if order.status is OrderStatus.SUBMITTED:
            # Already placed. Return it rather than creating a second order.
            return order, SubmissionResult(
                success=True, external_order_id=order.order_id,
                status=order.status.value, was_duplicate=True,
                message="this order was already submitted",
            )

        if not order.has_valid_confirmation:
            raise ConfirmationRequired(
                f"order {order.order_id} has no confirmation matching its current lines",
                order_id=order.order_id,
            )

        validation = await self.validate(order)
        if not validation.ok:
            order.mark_requires_review(
                now=self._clock.now(),
                reason=f"stock validation failed at submission: {validation.blocking_codes}",
            )
            await self._orders.save(order)
            raise OrderSubmissionFailed(
                f"stock changed after confirmation for order {order.order_id}",
                order_id=order.order_id,
                blocking_codes=list(validation.blocking_codes),
                failed_lines=[
                    {
                        "sku_id": line.sku_id,
                        "requested_units": line.requested_units,
                        "available_units": line.available_units,
                        "error_code": line.error_code,
                    }
                    for line in validation.failed_lines
                ],
            )

        key = idempotency_key or f"{order.order_id}:{order.snapshot_hash.value}"
        existing = await self._orders.find_submitted_by_idempotency_key(key)
        if existing is not None and existing.status is OrderStatus.SUBMITTED:
            return existing, SubmissionResult(
                success=True, external_order_id=existing.order_id,
                status=existing.status.value, was_duplicate=True,
                message="this submission was already processed",
            )

        order.mark_submitted(now=self._clock.now())
        order.idempotency_key = key
        result = await self._submission.submit(order, idempotency_key=key)
        if not result.success:
            # Nothing was placed. Say so; never report success the backend did not give.
            order.status = OrderStatus.REQUIRES_REVIEW
            order.submitted_at = None
            await self._orders.save(order)
            raise OrderSubmissionFailed(
                result.message or "order submission failed", order_id=order.order_id
            )
        saved = await self._orders.get(order.order_id) or order
        return saved, result

    async def cancel(self, order: Order) -> Order:
        order.cancel(now=self._clock.now())
        return await self._orders.save(order)

    # --- presentation -----------------------------------------------------
    async def to_dict(self, order: Order, *, include_validation: bool = False) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "order_id": order.order_id,
            "retailer_id": order.retailer_id,
            "distributor_id": order.distributor_id,
            "session_id": order.session_id,
            "status": order.status.value,
            "items": [
                {
                    "sku_id": line.sku_id,
                    "product_name": line.product_name,
                    "pack_size": line.pack_size,
                    "display_name": line.display_name,
                    "quantity_units": line.quantity_units,
                    "selling_unit": line.selling_unit,
                    "unit_price_inr": line.unit_price.to_display(),
                    "unit_price_paise": line.unit_price.paise,
                    "line_total_inr": line.line_total.to_display(),
                    "line_total_paise": line.line_total.paise,
                    "conversion_note": line.conversion_note,
                }
                for line in order.lines
            ],
            "subtotal_inr": order.subtotal.to_display(),
            "subtotal_paise": order.subtotal.paise,
            "total_units": order.total_units,
            "snapshot_hash": order.snapshot_hash.value if order.lines else None,
            "snapshot_hash_short": order.snapshot_hash.short if order.lines else None,
            "has_valid_confirmation": order.has_valid_confirmation,
            "readback_lines": order.readback_lines(),
            "created_at": order.created_at.isoformat() if order.created_at else None,
            "confirmed_at": order.confirmed_at.isoformat() if order.confirmed_at else None,
            "submitted_at": order.submitted_at.isoformat() if order.submitted_at else None,
        }
        if include_validation and order.lines:
            validation = await self.validate(order)
            payload["validation"] = {
                "ok": validation.ok,
                "blocking_codes": list(validation.blocking_codes),
                "lines": [
                    {
                        "sku_id": line.sku_id,
                        "ok": line.ok,
                        "error_code": line.error_code,
                        "message": line.message,
                        "available_units": line.available_units,
                        "stock_status": line.stock_status.value,
                    }
                    for line in validation.lines
                ],
            }
        return payload

    def oms_payload(self, order: Order) -> dict[str, Any]:
        """The structured order record for a distributor OMS.

        This is deliverable-grade output: retailer, distributor, lines with SKU, pack,
        quantity and unit price, the order value, and -- the part that matters for
        audit -- the hash of what the retailer actually consented to.
        """
        return {
            "order_id": order.order_id,
            "retailer_id": order.retailer_id,
            "distributor_id": order.distributor_id,
            "source_channel": "AI_TELECALLING",
            "source_session_id": order.session_id,
            "status": order.status.value,
            "currency": "INR",
            "lines": [
                {
                    "sku_id": line.sku_id,
                    "description": line.display_name,
                    "pack_size": line.pack_size,
                    "quantity": line.quantity_units,
                    "uom": line.selling_unit,
                    "unit_price_inr": float(line.unit_price.rupees),
                    "line_total_inr": float(line.line_total.rupees),
                }
                for line in order.lines
            ],
            "order_value_inr": float(order.subtotal.rupees),
            "confirmation": {
                "status": "CONFIRMED" if order.has_valid_confirmation else "NOT_CONFIRMED",
                "snapshot_hash": order.snapshot_hash.value if order.lines else None,
                "confirmed_at": order.confirmed_at.isoformat() if order.confirmed_at else None,
                "confirmed_text": (
                    order.confirmation.confirmed_text if order.confirmation else None
                ),
            },
            "submitted_at": order.submitted_at.isoformat() if order.submitted_at else None,
            "idempotency_key": order.idempotency_key,
        }
