"""Keep the test fixtures honest against the real workbook.

The unit suite runs against a literal copy of Product_Master in ``conftest.py`` so it
stays fast and hermetic. That copy is only useful if it still matches the file, and the
findings the business rules are built on -- the as-of date, the stock spread, the three
DNC retailers, the five opportunity values -- are only load-bearing if they are still
true. This test asserts both, and skips cleanly where the workbook is not present.
"""

from __future__ import annotations

import datetime as dt
from collections import Counter
from pathlib import Path

import pytest

from app.config import get_settings
from app.domain.entities.product import Product
from app.domain.enums import OpportunityType, StockStatus
from app.domain.rules.opportunity_parser import parse_opportunity
from app.domain.value_objects import Money

WORKBOOK = get_settings().workbook_path
pytestmark = pytest.mark.skipif(
    not Path(WORKBOOK).exists(), reason=f"workbook not available at {WORKBOOK}"
)


def _sheet(name: str) -> list[dict[str, object]]:
    import openpyxl

    workbook = openpyxl.load_workbook(WORKBOOK, data_only=True, read_only=True)
    try:
        rows = list(workbook[name].iter_rows(values_only=True))
    finally:
        workbook.close()
    header = [str(c).strip() if c is not None else "" for c in rows[0]]
    return [
        dict(zip(header, list(r) + [None] * (len(header) - len(r))))
        for r in rows[1:]
        if any(c is not None and str(c).strip() for c in r)
    ]


@pytest.fixture(scope="module")
def products() -> list[dict[str, object]]:
    return _sheet("Product_Master")


@pytest.fixture(scope="module")
def history() -> list[dict[str, object]]:
    return _sheet("Purchase_History")


@pytest.fixture(scope="module")
def inventory() -> list[dict[str, object]]:
    return _sheet("Distributor_Inventory")


@pytest.fixture(scope="module")
def prefs() -> list[dict[str, object]]:
    return _sheet("Retailer_Preferences")


class TestFixtureMatchesTheFile:
    def test_catalogue_fixture_is_identical_to_product_master(
        self, catalogue: list[Product], products: list[dict[str, object]]
    ) -> None:
        assert len(catalogue) == len(products) == 20
        fixture = {p.sku_id: p for p in catalogue}
        for row in products:
            sku = str(row["SKU_ID"])
            product = fixture[sku]
            assert product.brand == str(row["Brand"])
            assert product.product_name == str(row["Product_Name"])
            assert product.pack_size_raw == str(row["Pack_Size"])
            assert product.category == str(row["Category"])
            assert product.selling_unit == str(row["Selling_Unit"])
            assert product.moq_units == int(float(str(row["MOQ_Units"])))
            assert product.mrp == Money.from_rupees(str(row["MRP_INR"]))
            assert product.billing_price == Money.from_rupees(
                str(row["Distributor_Billing_Price_INR"])
            )


class TestFindingsStillHold:
    def test_dataset_as_of_date_is_2026_11_20(
        self, history: list[dict[str, object]]
    ) -> None:
        """Every row satisfies Order_Date + Days_Since_Last_Order = 2026-11-20.

        This is what licenses DATA_AS_OF_DATE. Were it to stop holding, reorder-due
        ratios and stock freshness would both quietly drift.
        """
        implied = Counter()
        for row in history:
            order_date = row["Order_Date"]
            if isinstance(order_date, dt.datetime):
                order_date = order_date.date()
            elif isinstance(order_date, str):
                order_date = dt.date.fromisoformat(order_date)
            days = int(float(str(row["Days_Since_Last_Order"])))
            implied[order_date + dt.timedelta(days=days)] += 1

        assert len(implied) == 1, f"several as-of dates implied: {dict(implied)}"
        assert next(iter(implied)) == dt.date(2026, 11, 20)
        assert get_settings().data_as_of_date == dt.date(2026, 11, 20)

    def test_inventory_snapshots_share_that_date(
        self, inventory: list[dict[str, object]]
    ) -> None:
        dates = set()
        for row in inventory:
            value = row["Last_Updated"]
            if isinstance(value, dt.datetime):
                value = value.date()
            elif isinstance(value, str):
                value = dt.date.fromisoformat(value)
            dates.add(value)
        assert dates == {dt.date(2026, 11, 20)}

    def test_every_moq_is_one(self, products: list[dict[str, object]]) -> None:
        """MOQ validation never binds on this data, which is why it is unit-tested
        against a synthetic MOQ rather than a scenario."""
        assert {int(float(str(r["MOQ_Units"]))) for r in products} == {1}

    def test_out_of_stock_rows_hold_zero_units(
        self, inventory: list[dict[str, object]]
    ) -> None:
        """No contradictory row -- status and units agree throughout, so the orderable
        check and the quantity check cannot disagree."""
        for row in inventory:
            status = StockStatus.parse(str(row["Stock_Status"]))
            units = int(float(str(row["Available_Stock_Units"])))
            if status is StockStatus.OUT_OF_STOCK:
                assert units == 0
            else:
                assert units > 0

    def test_three_retailers_are_do_not_call(
        self, prefs: list[dict[str, object]]
    ) -> None:
        blocked = {
            str(r["Retailer_ID"]) for r in prefs
            if str(r["Do_Not_Call_Flag"]).strip().lower() == "yes"
        }
        assert blocked == {"R001", "R025", "R082"}

    def test_every_opportunity_value_parses(
        self, prefs: list[dict[str, object]], catalogue: list[Product]
    ) -> None:
        """No value in the column falls through to an unparsed state, and the
        replenishment cue hiding in a cross-sell column is still classified correctly."""
        values = {str(r["Cross_Sell_Opportunity"]).strip() for r in prefs}
        assert len(values) == 5

        kinds = {value: parse_opportunity(value, catalogue).kind for value in values}
        assert kinds["Saffola Gold replenishment"] is OpportunityType.REPLENISHMENT
        assert kinds["Parachute 200 ml to 500 ml trade-up"] is OpportunityType.TRADE_UP
        assert kinds["No clear opportunity"] is OpportunityType.NONE
        assert sum(k is OpportunityType.CROSS_SELL for k in kinds.values()) == 2

    def test_five_product_names_span_multiple_packs(
        self, products: list[dict[str, object]]
    ) -> None:
        """Why SKU, not name, is identity -- and why pack ambiguity needs a question."""
        packs: dict[str, set[str]] = {}
        for row in products:
            packs.setdefault(str(row["Product_Name"]), set()).add(str(row["Pack_Size"]))
        multi = {name for name, sizes in packs.items() if len(sizes) > 1}
        assert multi == {
            "Parachute Coconut Oil", "Saffola Gold", "Saffola Oats",
            "Livon Serum", "Nihar Naturals Coconut Oil",
        }

    def test_purchase_history_is_one_row_per_retailer_sku(
        self, history: list[dict[str, object]]
    ) -> None:
        pairs = [(str(r["Retailer_ID"]), str(r["SKU_ID"])) for r in history]
        assert len(pairs) == 1000
        assert len(set(pairs)) == 1000
        per_retailer = Counter(retailer for retailer, _ in pairs)
        assert set(per_retailer.values()) == {10}

    def test_half_the_history_is_overdue(self, history: list[dict[str, object]], prefs) -> None:
        """The finding that forced recency confidence to be multiplicative: with
        frequencies of 4-33 days against days-since of 7-45, roughly half of all rows
        exceed a due ratio of 1.50 and would otherwise tie at the top of the ranking."""
        frequency = {
            str(r["Retailer_ID"]): int(float(str(r["Purchase_Frequency_Days"])))
            for r in prefs
        }
        overdue = sum(
            1 for r in history
            if int(float(str(r["Days_Since_Last_Order"])))
            / max(frequency[str(r["Retailer_ID"])], 1) > 1.5
        )
        assert overdue > len(history) * 0.4
