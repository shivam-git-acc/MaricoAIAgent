"""Stock, MOQ and price validation."""

from __future__ import annotations

import datetime as dt

import pytest

from app.domain.entities.order import Order
from app.domain.entities.product import Product
from app.domain.enums import StockStatus
from app.domain.exceptions import (
    InsufficientStock,
    InventoryUnavailable,
    MOQNotSatisfied,
    PriceOverrideRejected,
    ProductOutOfStock,
)
from app.domain.rules.order_rules import (
    check_moq,
    check_price_integrity,
    check_stock,
    max_orderable_units,
    validate_order,
)
from app.domain.value_objects import Money, Quantity
from tests.conftest import DATA_AS_OF, make_snapshot

MAX_AGE = 7


class TestStock:
    def test_available_stock_passes(self) -> None:
        check_stock(make_snapshot("P001", 134), 15, as_of=DATA_AS_OF, max_age_days=MAX_AGE)

    def test_out_of_stock_is_rejected(self) -> None:
        """Call_Scenarios CS03. 16 of the 200 inventory rows are out of stock."""
        snapshot = make_snapshot("P006", 0, StockStatus.OUT_OF_STOCK)
        with pytest.raises(ProductOutOfStock):
            check_stock(snapshot, 1, as_of=DATA_AS_OF, max_age_days=MAX_AGE)

    def test_over_available_is_rejected_not_trimmed(self) -> None:
        """Call_Scenarios CS13. Silently reducing 50 to 6 would have the retailer
        confirm an order they never agreed to; the real number must be reported so they
        can decide."""
        snapshot = make_snapshot("P006", 6, StockStatus.LOW_STOCK)
        with pytest.raises(InsufficientStock) as caught:
            check_stock(snapshot, 50, as_of=DATA_AS_OF, max_age_days=MAX_AGE)
        assert caught.value.details["available_units"] == 6

    def test_low_stock_up_to_the_limit_passes(self) -> None:
        snapshot = make_snapshot("P006", 6, StockStatus.LOW_STOCK)
        check_stock(snapshot, 6, as_of=DATA_AS_OF, max_age_days=MAX_AGE)

    def test_missing_snapshot_never_reads_as_available(self) -> None:
        with pytest.raises(InventoryUnavailable):
            check_stock(None, 1, as_of=DATA_AS_OF, max_age_days=MAX_AGE)

    def test_stale_snapshot_never_reads_as_available(self) -> None:
        """A lookup failure must become "I cannot confirm availability", never a yes."""
        snapshot = make_snapshot("P001", 134, last_updated=dt.date(2026, 10, 1))
        with pytest.raises(InventoryUnavailable):
            check_stock(snapshot, 1, as_of=DATA_AS_OF, max_age_days=MAX_AGE)

    def test_the_real_snapshot_date_is_fresh_against_the_dataset_today(self) -> None:
        """Every inventory row is stamped 2026-11-20, which is also the dataset's own
        today. Judged against the real wall clock the whole file would read as stale,
        which is the entire reason DATA_AS_OF_DATE exists."""
        snapshot = make_snapshot("P001", 134, last_updated=dt.date(2026, 11, 20))
        assert not snapshot.is_stale(DATA_AS_OF, MAX_AGE)
        assert snapshot.is_stale(dt.date(2026, 12, 8), MAX_AGE)


class TestMaxOrderable:
    @pytest.mark.parametrize(
        ("snapshot", "expected"),
        [
            (make_snapshot("P001", 134), 134),
            (make_snapshot("P006", 6, StockStatus.LOW_STOCK), 6),
            (make_snapshot("P006", 0, StockStatus.OUT_OF_STOCK), 0),
            (None, 0),
        ],
    )
    def test_never_optimistic(self, snapshot: object, expected: int) -> None:
        assert max_orderable_units(
            snapshot, as_of=DATA_AS_OF, max_age_days=MAX_AGE  # type: ignore[arg-type]
        ) == expected

    def test_stale_reports_zero(self) -> None:
        stale = make_snapshot("P001", 134, last_updated=dt.date(2026, 10, 1))
        assert max_orderable_units(stale, as_of=DATA_AS_OF, max_age_days=MAX_AGE) == 0


class TestMOQ:
    def test_passes_at_the_minimum(self, by_sku: dict[str, Product]) -> None:
        check_moq(by_sku["P001"], 1)

    def test_rejects_below_the_minimum(self) -> None:
        """No SKU in this catalogue has an MOQ above 1, so this never binds on the
        supplied data. It is implemented and tested anyway: MOQ is real in Marico's
        trade terms, and a validation gap that only surfaces when the data changes is
        the kind that ships unnoticed."""
        product = Product(
            sku_id="P099", brand="Saffola", product_name="Saffola Masala Oats",
            pack_size_raw="40 g", category="Foods", mrp=Money.from_rupees(20),
            billing_price=Money.from_rupees(16), selling_unit="sachet", moq_units=24,
        )
        with pytest.raises(MOQNotSatisfied):
            check_moq(product, 12)
        check_moq(product, 24)

    def test_every_catalogue_sku_has_moq_one(self, catalogue: list[Product]) -> None:
        assert {p.moq_units for p in catalogue} == {1}


class TestPriceIntegrity:
    def test_catalogue_price_passes(self, by_sku: dict[str, Product]) -> None:
        order = Order(order_id="o", retailer_id="R043", distributor_id="D005", session_id="s")
        line = order.add_line(by_sku["P001"], Quantity(5))
        check_price_integrity(line, by_sku["P001"])

    def test_a_tampered_price_cannot_reach_submission(
        self, by_sku: dict[str, Product]
    ) -> None:
        """Call_Scenarios CS08. The aggregate makes a discount unconstructible, and this
        is the backstop behind it: even a line built with an altered price is caught."""
        import dataclasses

        order = Order(order_id="o", retailer_id="R043", distributor_id="D005", session_id="s")
        order.add_line(by_sku["P001"], Quantity(5))
        order.lines[0] = dataclasses.replace(
            order.lines[0], unit_price=Money.from_rupees(150)
        )
        with pytest.raises(PriceOverrideRejected):
            check_price_integrity(order.lines[0], by_sku["P001"])


class TestValidateOrder:
    def test_reports_every_failure_not_just_the_first(
        self, by_sku: dict[str, Product]
    ) -> None:
        """One turn describing the whole problem beats dragging the retailer through a
        sequence of single-line rejections."""
        order = Order(order_id="o", retailer_id="R043", distributor_id="D005", session_id="s")
        order.add_line(by_sku["P001"], Quantity(15))
        order.add_line(by_sku["P006"], Quantity(3))
        order.add_line(by_sku["P010"], Quantity(50))

        result = validate_order(
            order,
            products={s: by_sku[s] for s in ("P001", "P006", "P010")},
            snapshots={
                "P001": make_snapshot("P001", 134),
                "P006": make_snapshot("P006", 0, StockStatus.OUT_OF_STOCK),
                "P010": make_snapshot("P010", 8, StockStatus.LOW_STOCK),
            },
            as_of=DATA_AS_OF, max_age_days=MAX_AGE,
        )

        assert not result.ok
        assert len(result.failed_lines) == 2
        assert set(result.blocking_codes) == {"PRODUCT_OUT_OF_STOCK", "INSUFFICIENT_STOCK"}
        by_line = {line.sku_id: line for line in result.lines}
        assert by_line["P001"].ok
        assert by_line["P010"].available_units == 8

    def test_a_clean_order_validates(self, by_sku: dict[str, Product]) -> None:
        order = Order(order_id="o", retailer_id="R043", distributor_id="D005", session_id="s")
        order.add_line(by_sku["P001"], Quantity(15))
        result = validate_order(
            order, products={"P001": by_sku["P001"]},
            snapshots={"P001": make_snapshot("P001", 134)},
            as_of=DATA_AS_OF, max_age_days=MAX_AGE,
        )
        assert result.ok
        assert result.lines[0].stock_status is StockStatus.AVAILABLE

    def test_a_sku_that_left_the_catalogue_blocks(self, by_sku: dict[str, Product]) -> None:
        order = Order(order_id="o", retailer_id="R043", distributor_id="D005", session_id="s")
        order.add_line(by_sku["P001"], Quantity(1))
        result = validate_order(
            order, products={}, snapshots={}, as_of=DATA_AS_OF, max_age_days=MAX_AGE
        )
        assert not result.ok
        assert result.blocking_codes == ("PRODUCT_NOT_FOUND",)
