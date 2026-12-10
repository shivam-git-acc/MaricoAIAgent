"""The order aggregate and the confirmation gate.

These are the invariants that stand between a model's suggestion and a real order.
Several map directly onto the negative tests the foundation pack's testing strategy
demands (doc 09 section 3).
"""

from __future__ import annotations

import datetime as dt

import pytest

from app.domain.entities.order import Order, OrderConfirmation
from app.domain.entities.product import Product
from app.domain.enums import OrderStatus
from app.domain.exceptions import (
    ConfirmationRequired,
    ConfirmationStale,
    EmptyOrder,
    OrderNotMutable,
)
from app.domain.value_objects import Money, Quantity

NOW = dt.datetime(2026, 11, 20, 17, 30, tzinfo=dt.timezone.utc)


@pytest.fixture
def order() -> Order:
    return Order(
        order_id="draft_1", retailer_id="R043", distributor_id="D005", session_id="s1"
    )


@pytest.fixture
def filled(order: Order, by_sku: dict[str, Product]) -> Order:
    """The brief's illustrative order: 15 x 500 ml, 10 x 200 ml, 10 litres of Gold."""
    order.add_line(by_sku["P001"], Quantity(15))
    order.add_line(by_sku["P002"], Quantity(10))
    order.add_line(
        by_sku["P006"], Quantity(10),
        conversion_note="MEASURED_TO_PACK_UNIT_PREFERENCE: 10 litre -> 10 x 1 litre",
    )
    return order


class TestTotals:
    def test_matches_the_briefs_illustrative_order(self, filled: Order) -> None:
        assert filled.subtotal == Money.from_rupees(5160)
        assert filled.total_units == 35

    def test_total_is_the_sum_of_the_lines_the_retailer_heard(self, filled: Order) -> None:
        assert filled.subtotal == sum(
            (line.line_total for line in filled.lines), Money.zero()
        )

    def test_readback_names_the_pack_on_every_line(self, filled: Order) -> None:
        lines = filled.readback_lines()
        assert lines == [
            "Parachute Coconut Oil 500 ml: 15 pieces",
            "Parachute Coconut Oil 200 ml: 10 pieces",
            "Saffola Gold 1 litre: 10 1-litre packs",
        ]


class TestPriceAuthority:
    def test_add_line_accepts_no_price(self) -> None:
        """Call_Scenarios CS08. The agent has no pricing authority, and the aggregate
        makes that structural rather than a rule somebody must remember: there is no
        parameter through which a price could be supplied."""
        import inspect

        assert "price" not in inspect.signature(Order.add_line).parameters
        assert "unit_price" not in inspect.signature(Order.add_line).parameters

    def test_line_price_comes_from_the_catalogue(
        self, order: Order, by_sku: dict[str, Product]
    ) -> None:
        line = order.add_line(by_sku["P001"], Quantity(5))
        assert line.unit_price == by_sku["P001"].billing_price

    def test_billing_price_not_mrp(
        self, order: Order, by_sku: dict[str, Product]
    ) -> None:
        """MRP is reference information. Using it would overstate this order by 25%."""
        order.add_line(by_sku["P001"], Quantity(10))
        assert order.subtotal == Money.from_rupees(1760)
        assert order.subtotal != Money.from_rupees(2200)


class TestConfirmationGate:
    def test_submission_requires_confirmation(self, filled: Order) -> None:
        with pytest.raises(ConfirmationRequired):
            filled.mark_submitted(now=NOW)

    def test_confirmation_then_submission(self, filled: Order) -> None:
        snapshot = filled.mark_pending_confirmation(now=NOW)
        filled.record_confirmation(snapshot_hash=snapshot, now=NOW,
                                   confirmed_text="Haan, confirm kar dijiye")
        filled.mark_submitted(now=NOW)
        assert filled.status is OrderStatus.SUBMITTED
        assert filled.submitted_at == NOW

    def test_quantity_change_voids_the_confirmation(self, filled: Order) -> None:
        """Call_Scenarios CS04. A confirmation stored as a bare flag would survive this
        change and let a 15-unit order ship against a 10-unit consent."""
        snapshot = filled.mark_pending_confirmation(now=NOW)
        filled.record_confirmation(snapshot_hash=snapshot, now=NOW)
        assert filled.has_valid_confirmation

        filled.reopen_for_amendment(now=NOW)
        filled.set_line_quantity("P001", Quantity(20))

        assert not filled.has_valid_confirmation
        assert filled.status is OrderStatus.DRAFT
        with pytest.raises(ConfirmationRequired):
            filled.mark_submitted(now=NOW)

    def test_a_stale_confirmation_cannot_be_replayed(self, filled: Order) -> None:
        snapshot = filled.mark_pending_confirmation(now=NOW)
        filled.record_confirmation(snapshot_hash=snapshot, now=NOW)
        filled.reopen_for_amendment(now=NOW)
        filled.set_line_quantity("P001", Quantity(20))
        with pytest.raises(ConfirmationStale):
            filled.record_confirmation(snapshot_hash=snapshot, now=NOW)

    def test_adding_an_item_after_readback_voids_consent(self, filled: Order) -> None:
        """Call_Scenarios CS17: the retailer corrects the read-back."""
        snapshot = filled.mark_pending_confirmation(now=NOW)
        filled.add_line(_product("P019", 180), Quantity(2))
        assert filled.status is OrderStatus.DRAFT
        with pytest.raises(ConfirmationStale):
            filled.record_confirmation(snapshot_hash=snapshot, now=NOW)

    def test_removing_an_item_voids_consent(self, filled: Order) -> None:
        snapshot = filled.mark_pending_confirmation(now=NOW)
        filled.record_confirmation(snapshot_hash=snapshot, now=NOW)
        filled.reopen_for_amendment(now=NOW)
        filled.remove_line("P002")
        assert not filled.has_valid_confirmation

    def test_an_empty_order_cannot_be_confirmed(self, order: Order) -> None:
        with pytest.raises(EmptyOrder):
            order.mark_pending_confirmation(now=NOW)

    def test_reconfirming_the_amended_order_works(self, filled: Order) -> None:
        first = filled.mark_pending_confirmation(now=NOW)
        filled.record_confirmation(snapshot_hash=first, now=NOW)
        filled.reopen_for_amendment(now=NOW)
        filled.set_line_quantity("P001", Quantity(20))
        second = filled.mark_pending_confirmation(now=NOW)
        assert second != first
        filled.record_confirmation(snapshot_hash=second, now=NOW)
        filled.mark_submitted(now=NOW)
        assert filled.subtotal == Money.from_rupees(6040)


class TestImmutabilityOfSubmittedOrders:
    @pytest.fixture
    def submitted(self, filled: Order) -> Order:
        snapshot = filled.mark_pending_confirmation(now=NOW)
        filled.record_confirmation(snapshot_hash=snapshot, now=NOW)
        filled.mark_submitted(now=NOW)
        return filled

    def test_cannot_add(self, submitted: Order) -> None:
        with pytest.raises(OrderNotMutable):
            submitted.add_line(_product("P019", 180), Quantity(1))

    def test_cannot_change_quantity(self, submitted: Order) -> None:
        with pytest.raises(OrderNotMutable):
            submitted.set_line_quantity("P001", Quantity(1))

    def test_cannot_remove(self, submitted: Order) -> None:
        with pytest.raises(OrderNotMutable):
            submitted.remove_line("P001")

    def test_cannot_reopen(self, submitted: Order) -> None:
        """An amendment to a placed order is a new order, not a mutation of this one."""
        with pytest.raises(OrderNotMutable):
            submitted.reopen_for_amendment(now=NOW)

    def test_cannot_cancel(self, submitted: Order) -> None:
        with pytest.raises(OrderNotMutable):
            submitted.cancel(now=NOW)


class TestLineMerging:
    def test_adding_the_same_sku_tops_up(
        self, order: Order, by_sku: dict[str, Product]
    ) -> None:
        order.add_line(by_sku["P001"], Quantity(10))
        order.add_line(by_sku["P001"], Quantity(5))
        assert len(order.lines) == 1
        assert order.line_for("P001").quantity_units == 15

    def test_replace_existing_overrides_instead_of_adding(
        self, order: Order, by_sku: dict[str, Product]
    ) -> None:
        """"Make it 15" must not become 25."""
        order.add_line(by_sku["P001"], Quantity(10))
        order.add_line(by_sku["P001"], Quantity(15), replace_existing=True)
        assert order.line_for("P001").quantity_units == 15

    def test_conversion_note_survives_onto_the_line(self, filled: Order) -> None:
        assert "10 litre" in (filled.line_for("P006").conversion_note or "")


class TestRequiresReview:
    def test_stock_conflict_at_submission_drops_consent(self, filled: Order) -> None:
        snapshot = filled.mark_pending_confirmation(now=NOW)
        filled.record_confirmation(snapshot_hash=snapshot, now=NOW)
        filled.mark_requires_review(now=NOW, reason="stock moved after confirmation")
        assert filled.status is OrderStatus.REQUIRES_REVIEW
        assert not filled.has_valid_confirmation
        with pytest.raises(ConfirmationRequired):
            filled.mark_submitted(now=NOW)


def _product(sku: str, price: int) -> Product:
    return Product(
        sku_id=sku, brand="Saffola", product_name="Saffola Honey", pack_size_raw="500 g",
        category="Foods", mrp=Money.from_rupees(225),
        billing_price=Money.from_rupees(price), selling_unit="piece", moq_units=1,
    )


class TestConsentLiveness:
    """Regression guard for a bug found during integration testing.

    Confirmation rows are kept in the database as an audit trail. An order that was
    confirmed and then pushed to REQUIRES_REVIEW -- because stock moved between
    confirmation and submission -- therefore still has a stored consent row whose hash
    matches its unchanged lines. Reloading it resurrected that consent, so a retry
    after stock was restocked could have placed an order the retailer had already been
    told was not placed.

    Consent validity is a function of hash match *and* status, and the aggregate
    enforces that itself rather than relying on the loader to withhold the row.
    """

    @pytest.mark.parametrize(
        "status",
        [
            OrderStatus.DRAFT,
            OrderStatus.PENDING_CONFIRMATION,
            OrderStatus.REQUIRES_REVIEW,
            OrderStatus.CANCELLED,
        ],
    )
    def test_consent_is_not_live_outside_confirmed_or_submitted(
        self, filled: Order, status: OrderStatus
    ) -> None:
        snapshot = filled.mark_pending_confirmation(now=NOW)
        filled.record_confirmation(snapshot_hash=snapshot, now=NOW)
        assert filled.has_valid_confirmation

        # Simulate a reload that re-attached the stored consent row in a state where
        # consent is not live.
        filled.status = status
        assert filled.confirmation is not None
        assert not filled.has_valid_confirmation

    def test_requires_review_cannot_be_submitted_even_with_stored_consent(
        self, filled: Order
    ) -> None:
        snapshot = filled.mark_pending_confirmation(now=NOW)
        filled.record_confirmation(snapshot_hash=snapshot, now=NOW)
        filled.mark_requires_review(now=NOW, reason="stock moved")
        filled.confirmation = OrderConfirmation(
            snapshot_hash=filled.snapshot_hash, confirmed_at=NOW,
            source_message_id=None, confirmed_text="haan",
        )
        with pytest.raises(ConfirmationRequired):
            filled.mark_submitted(now=NOW)

    def test_consent_remains_live_through_submission(self, filled: Order) -> None:
        snapshot = filled.mark_pending_confirmation(now=NOW)
        filled.record_confirmation(snapshot_hash=snapshot, now=NOW)
        filled.mark_submitted(now=NOW)
        assert filled.status is OrderStatus.SUBMITTED
        assert filled.has_valid_confirmation
