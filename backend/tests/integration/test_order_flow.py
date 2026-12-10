"""Order capture end to end, against real PostgreSQL and the real workbook.

Values asserted here come from the supplied data, not from invented fixtures: R043's
distributor D005 genuinely has both Saffola Gold SKUs out of stock and only 13 units of
Parachute 1 litre, and R001 genuinely carries the do-not-call flag.
"""

from __future__ import annotations

import pytest

from app.domain.enums import OrderStatus
from app.domain.exceptions import (
    ConfirmationRequired,
    ConfirmationStale,
    OrderNotMutable,
    OrderSubmissionFailed,
    RetailerNotCallable,
)
from app.domain.rules.dnc_rules import require_callable
from app.domain.rules.quantity_parser import parse_quantity
from app.domain.value_objects import Money
from tests.integration.conftest import pytestmark  # noqa: F401

RETAILER = "R043"          # Sai Kirana Store, Delhi, distributor D005
DISTRIBUTOR = "D005"


@pytest.fixture
async def draft(services, call_session_factory):
    await call_session_factory("sess_test", RETAILER, DISTRIBUTOR)
    return await services.orders.get_or_create_draft(
        session_id="sess_test", retailer_id=RETAILER, distributor_id=DISTRIBUTOR
    )


class TestHappyPath:
    async def test_capture_readback_confirm_submit(self, services, draft) -> None:
        orders = services.orders

        added = await orders.add_item(
            draft, sku_id="P001", quantity=15, unit="pieces"
        )
        assert added.ok
        order = added.order

        added = await orders.add_item(order, sku_id="P002", quantity=10, unit="pieces")
        assert added.ok
        order = added.order

        assert order.subtotal == Money.from_rupees(15 * 176 + 10 * 84)

        request = await orders.request_confirmation(order)
        assert request.order.status is OrderStatus.PENDING_CONFIRMATION
        assert request.validation.ok
        assert len(request.readback_lines) == 2

        confirmed = await orders.confirm(
            request.order, snapshot_hash=request.snapshot_hash,
            confirmed_text="Haan, confirm kar dijiye",
        )
        assert confirmed.status is OrderStatus.CONFIRMED

        submitted, result = await orders.submit(confirmed)
        assert result.success
        assert submitted.status is OrderStatus.SUBMITTED
        assert submitted.submitted_at is not None

    async def test_submitted_order_survives_a_reload(self, services, draft) -> None:
        """The confirmation must still be attached after the aggregate is rebuilt from
        the database, or a restart would lose the proof of consent."""
        orders = services.orders
        added = await orders.add_item(draft, sku_id="P001", quantity=5, unit="pieces")
        request = await orders.request_confirmation(added.order)
        confirmed = await orders.confirm(
            request.order, snapshot_hash=request.snapshot_hash
        )
        await orders.submit(confirmed)

        reloaded = await orders.get(draft.order_id)
        assert reloaded.status is OrderStatus.SUBMITTED
        assert reloaded.has_valid_confirmation
        assert reloaded.confirmation is not None

    async def test_oms_payload_is_complete(self, services, draft) -> None:
        """The structured order record the challenge asks for: retailer, distributor,
        SKUs, quantities, order value and confirmation status."""
        orders = services.orders
        added = await orders.add_item(draft, sku_id="P001", quantity=15, unit="pieces")
        request = await orders.request_confirmation(added.order)
        confirmed = await orders.confirm(
            request.order, snapshot_hash=request.snapshot_hash, confirmed_text="haan"
        )
        submitted, _ = await orders.submit(confirmed)

        payload = orders.oms_payload(submitted)
        assert payload["retailer_id"] == RETAILER
        assert payload["distributor_id"] == DISTRIBUTOR
        assert payload["order_value_inr"] == 2640.0
        assert payload["confirmation"]["status"] == "CONFIRMED"
        assert payload["confirmation"]["snapshot_hash"]
        assert payload["lines"][0]["sku_id"] == "P001"
        assert payload["lines"][0]["uom"] == "piece"
        assert payload["idempotency_key"]


class TestInventoryGate:
    async def test_out_of_stock_sku_cannot_be_added(self, services, draft) -> None:
        """Call_Scenarios CS03. P006 (Saffola Gold 1 litre) is genuinely out of stock
        at D005 in the supplied inventory."""
        change = await services.orders.add_item(
            draft, sku_id="P006", quantity=5, unit="1-litre pack"
        )
        assert not change.ok
        assert change.error_code == "PRODUCT_OUT_OF_STOCK"
        assert change.order is not None and change.order.is_empty

    async def test_over_available_reports_the_real_number(self, services, draft) -> None:
        """Call_Scenarios CS13. D005 holds 13 units of P003; asking for 40 must state
        13 and ask, not quietly book 13."""
        change = await services.orders.add_item(
            draft, sku_id="P003", quantity=40, unit="pieces"
        )
        assert not change.ok
        assert change.error_code == "INSUFFICIENT_STOCK"
        assert change.available_units == 13
        assert "13" in (change.question or "")
        assert change.order is not None and change.order.is_empty

    async def test_exactly_available_is_accepted(self, services, draft) -> None:
        change = await services.orders.add_item(
            draft, sku_id="P003", quantity=13, unit="pieces"
        )
        assert change.ok
        assert change.line is not None and change.line.quantity_units == 13

    async def test_topping_up_past_stock_is_refused(self, services, draft) -> None:
        """Two additions that are each fine but together exceed stock must be caught."""
        orders = services.orders
        first = await orders.add_item(draft, sku_id="P003", quantity=10, unit="pieces")
        assert first.ok
        second = await orders.add_item(first.order, sku_id="P003", quantity=10, unit="pieces")
        assert not second.ok
        assert second.error_code == "INSUFFICIENT_STOCK"
        assert second.order.line_for("P003").quantity_units == 10

    async def test_stock_is_checked_against_the_mapped_distributor(self, services) -> None:
        """P006 is out of stock at D005 but in stock at D008. The same SKU must give
        different answers for retailers mapped to different distributors."""
        at_d005 = await services.inventory.get("D005", "P006")
        at_d008 = await services.inventory.get("D008", "P006")
        assert at_d005.status.value == "OUT_OF_STOCK"
        assert at_d008.max_orderable_units > 0


class TestUnitConversion:
    async def test_ten_litres_of_saffola_gold_where_it_is_stocked(
        self, services, call_session_factory
    ) -> None:
        """The workbook README's rule, exercised through the full service.

        R079 is mapped to D008, which holds 13 units of P006 -- enough for ten.
        """
        await call_session_factory("sess_gold", "R079", "D008")
        draft = await services.orders.get_or_create_draft(
            session_id="sess_gold", retailer_id="R079", distributor_id="D008"
        )
        change = await services.orders.add_item(
            draft, product_text="Saffola Gold", quantity=10, unit="litre"
        )
        assert change.ok
        assert change.line.sku_id == "P006"
        assert change.line.quantity_units == 10
        assert "10 litre" in (change.conversion_note or "")

    async def test_boxes_are_refused_with_a_question(self, services, draft) -> None:
        """Call_Scenarios CS07."""
        change = await services.orders.add_item(
            draft, product_text="Parachute Coconut Oil 500 ml", quantity=2, unit="boxes"
        )
        assert not change.ok
        assert change.error_code == "UNDEFINED_BULK_UNIT"
        assert "boxes" in (change.question or "")
        assert change.order.is_empty

    async def test_ambiguous_pack_asks_which(self, services, draft) -> None:
        """Call_Scenarios CS12: "Parachute Coconut Oil" spans three packs."""
        change = await services.orders.add_item(
            draft, product_text="Parachute Coconut Oil", quantity=15
        )
        assert not change.ok
        assert change.question is not None
        assert "500 ml" in change.question

    async def test_vague_quantity_asks_rather_than_guessing(self, services, draft) -> None:
        """Call_Scenarios CS11."""
        change = await services.orders.add_item(
            draft, sku_id="P001",
            quantity_parse=parse_quantity("thoda zyada bhej do"),
        )
        assert not change.ok
        assert change.error_code == "AMBIGUOUS_QUANTITY"
        assert change.question
        assert change.order.is_empty

    async def test_colloquial_dozen_is_understood(self, services, draft) -> None:
        change = await services.orders.add_item(
            draft, sku_id="P001", quantity_parse=parse_quantity("ek dozen bhej do")
        )
        assert change.ok
        assert change.line.quantity_units == 12


class TestConfirmationGate:
    async def test_submission_without_confirmation_is_refused(
        self, services, draft
    ) -> None:
        added = await services.orders.add_item(draft, sku_id="P001", quantity=5, unit="pieces")
        with pytest.raises(ConfirmationRequired):
            await services.orders.submit(added.order)

    async def test_quantity_change_after_confirmation_voids_it(
        self, services, draft
    ) -> None:
        """Call_Scenarios CS04: 10 becomes 15 before the order goes out."""
        orders = services.orders
        added = await orders.add_item(draft, sku_id="P001", quantity=10, unit="pieces")
        request = await orders.request_confirmation(added.order)
        confirmed = await orders.confirm(
            request.order, snapshot_hash=request.snapshot_hash
        )
        assert confirmed.has_valid_confirmation

        changed = await orders.update_item(confirmed, "P001", 15)
        assert changed.ok
        assert not changed.order.has_valid_confirmation
        assert changed.order.status is OrderStatus.DRAFT

        with pytest.raises(ConfirmationRequired):
            await orders.submit(changed.order)

        second = await orders.request_confirmation(changed.order)
        assert second.snapshot_hash != request.snapshot_hash
        final = await orders.confirm(second.order, snapshot_hash=second.snapshot_hash)
        submitted, _ = await orders.submit(final)
        assert submitted.line_for("P001").quantity_units == 15
        assert submitted.subtotal == Money.from_rupees(15 * 176)

    async def test_a_stale_snapshot_hash_is_rejected(self, services, draft) -> None:
        orders = services.orders
        added = await orders.add_item(draft, sku_id="P001", quantity=10, unit="pieces")
        request = await orders.request_confirmation(added.order)
        changed = await orders.update_item(request.order, "P001", 12)
        with pytest.raises(ConfirmationStale):
            await orders.confirm(changed.order, snapshot_hash=request.snapshot_hash)

    async def test_readback_is_refused_while_a_line_is_invalid(
        self, services, draft
    ) -> None:
        """The retailer must never be asked to confirm something unfulfillable."""
        orders = services.orders
        added = await orders.add_item(draft, sku_id="P003", quantity=13, unit="pieces")
        order = added.order
        # Force the line past stock behind the service's back, as a stock movement would.
        from app.domain.value_objects import Quantity

        order.set_line_quantity("P003", Quantity(99))
        await services.order_repository.save(order)
        with pytest.raises(ConfirmationRequired):
            await orders.request_confirmation(order)

    async def test_an_empty_order_cannot_be_read_back(self, services, draft) -> None:
        from app.domain.exceptions import EmptyOrder

        with pytest.raises(EmptyOrder):
            await services.orders.request_confirmation(draft)


class TestIdempotencyAndImmutability:
    async def test_resubmitting_returns_the_same_order(self, services, draft) -> None:
        """A duplicate order is a real financial event for the retailer."""
        orders = services.orders
        added = await orders.add_item(draft, sku_id="P001", quantity=5, unit="pieces")
        request = await orders.request_confirmation(added.order)
        confirmed = await orders.confirm(request.order, snapshot_hash=request.snapshot_hash)
        first, first_result = await orders.submit(confirmed)
        second, second_result = await orders.submit(first)

        assert first.order_id == second.order_id
        assert second_result.was_duplicate
        assert first_result.success and second_result.success

    async def test_a_submitted_order_cannot_be_edited(self, services, draft) -> None:
        """Call_Scenarios CS17's stricter sibling: later conversation must not reach
        back into an order already placed."""
        orders = services.orders
        added = await orders.add_item(draft, sku_id="P001", quantity=5, unit="pieces")
        request = await orders.request_confirmation(added.order)
        confirmed = await orders.confirm(request.order, snapshot_hash=request.snapshot_hash)
        submitted, _ = await orders.submit(confirmed)

        with pytest.raises(OrderNotMutable):
            await orders.add_item(submitted, sku_id="P002", quantity=1, unit="pieces")
        with pytest.raises(OrderNotMutable):
            await orders.remove_item(submitted, "P001")

    async def test_a_submitted_order_is_not_reused_as_the_session_draft(
        self, services, draft
    ) -> None:
        orders = services.orders
        added = await orders.add_item(draft, sku_id="P001", quantity=5, unit="pieces")
        request = await orders.request_confirmation(added.order)
        confirmed = await orders.confirm(request.order, snapshot_hash=request.snapshot_hash)
        await orders.submit(confirmed)

        fresh = await orders.get_or_create_draft(
            session_id="sess_test", retailer_id=RETAILER, distributor_id=DISTRIBUTOR
        )
        assert fresh.order_id != draft.order_id
        assert fresh.is_empty


class TestStockMovesAfterConfirmation:
    async def test_order_goes_to_review_and_is_not_reported_as_placed(
        self, services, session, draft
    ) -> None:
        """A confirmed order whose stock has since gone must not submit, and the
        retailer must be told it was not placed."""
        from sqlalchemy import text as sql_text

        orders = services.orders
        added = await orders.add_item(draft, sku_id="P003", quantity=10, unit="pieces")
        request = await orders.request_confirmation(added.order)
        confirmed = await orders.confirm(request.order, snapshot_hash=request.snapshot_hash)

        await session.execute(sql_text(
            "UPDATE inventory_snapshots SET available_stock_units = 2, "
            "stock_status = 'LOW_STOCK' WHERE distributor_id = 'D005' AND sku_id = 'P003'"
        ))
        await session.flush()

        with pytest.raises(OrderSubmissionFailed) as caught:
            await orders.submit(confirmed)
        assert caught.value.details["blocking_codes"] == ["INSUFFICIENT_STOCK"]

        reloaded = await orders.get(confirmed.order_id)
        assert reloaded.status is OrderStatus.REQUIRES_REVIEW
        assert not reloaded.has_valid_confirmation


class TestDoNotCall:
    async def test_dnc_retailer_blocks_call_initiation(self, services) -> None:
        """R001 Sharma Traders -- the retailer the brief's own example call greets."""
        context = await services.retailer_context.get("R001")
        assert not context.eligibility.callable
        with pytest.raises(RetailerNotCallable):
            require_callable(context.retailer, context.preferences)

        priority = await services.retailer_context.call_priority(context)
        assert priority["callable"] is False
        assert priority["priority_score"] == 0.0

    async def test_spoken_opt_out_is_written_and_audited(self, services, session) -> None:
        """Call_Scenarios CS16. R043 starts callable; after the request it is not."""
        from sqlalchemy import text as sql_text

        before = await services.retailer_context.get(RETAILER)
        assert before.eligibility.callable

        result = await services.dnc.set_do_not_call(
            retailer_id=RETAILER, value=True, session_id="sess_test",
            source="RETAILER_REQUEST", note="aage call mat karna",
        )
        assert result["changed"] is True

        after = await services.retailer_context.get(RETAILER)
        assert not after.eligibility.callable

        audit = (await session.execute(sql_text(
            "SELECT previous_value, new_value, source, note FROM dnc_audit "
            "WHERE retailer_id = :r"
        ), {"r": RETAILER})).all()
        assert len(audit) == 1
        assert audit[0] == (False, True, "RETAILER_REQUEST", "aage call mat karna")

    async def test_repeating_an_opt_out_is_a_no_op(self, services) -> None:
        await services.dnc.set_do_not_call(
            retailer_id=RETAILER, value=True, session_id="s", source="RETAILER_REQUEST"
        )
        second = await services.dnc.set_do_not_call(
            retailer_id=RETAILER, value=True, session_id="s", source="RETAILER_REQUEST"
        )
        assert second["changed"] is False
