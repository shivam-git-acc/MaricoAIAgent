"""Shared test fixtures.

The catalogue fixture mirrors all twenty rows of ``Product_Master`` literally rather
than reading the workbook. Unit tests stay hermetic and fast, and the fixture doubles as
documentation of the data the rules were written against. ``test_workbook_fidelity``
asserts it still matches the real file, so the two cannot drift apart silently.
"""

from __future__ import annotations

import datetime as dt

import pytest

from app.clock import FrozenClock
from app.domain.entities.inventory_snapshot import InventorySnapshot
from app.domain.entities.product import Product
from app.domain.entities.purchase_record import PurchaseRecord
from app.domain.entities.retailer import (
    CallingWindow,
    Opportunity,
    Retailer,
    RetailerPreferences,
)
from app.domain.enums import Language, OpportunityType, StockStatus
from app.domain.rules.recommendation_rules import load_config
from app.domain.value_objects import Money

DATA_AS_OF = dt.date(2026, 11, 20)
NOW = dt.datetime(2026, 11, 20, 17, 30, tzinfo=dt.timezone.utc)

# SKU, brand, name, pack, category, MRP, billing price, selling unit, MOQ
_PRODUCT_ROWS: tuple[tuple[str, str, str, str, str, int, int, str, int], ...] = (
    ("P001", "Parachute", "Parachute Coconut Oil", "500 ml", "Coconut oil", 220, 176, "piece", 1),
    ("P002", "Parachute", "Parachute Coconut Oil", "200 ml", "Coconut oil", 105, 84, "piece", 1),
    ("P003", "Parachute", "Parachute Coconut Oil", "1 litre", "Coconut oil", 410, 328, "piece", 1),
    ("P004", "Parachute", "Parachute Advansed Jasmine", "200 ml", "Coconut oil", 120, 96, "piece", 1),
    ("P005", "Parachute", "Parachute Advansed Aloe Vera", "200 ml", "Coconut oil", 125, 100, "piece", 1),
    ("P006", "Saffola", "Saffola Gold", "1 litre", "Edible oil", 210, 168, "1-litre pack", 1),
    ("P007", "Saffola", "Saffola Gold", "5 litre", "Edible oil", 1025, 820, "5-litre pack", 1),
    ("P008", "Saffola", "Saffola Active", "1 litre", "Edible oil", 195, 156, "1-litre pack", 1),
    ("P009", "Saffola", "Saffola Oats", "500 g", "Foods", 190, 152, "piece", 1),
    ("P010", "Saffola", "Saffola Oats", "1 kg", "Foods", 350, 280, "piece", 1),
    ("P011", "Saffola", "Saffola Masala Oats", "40 g", "Foods", 20, 16, "sachet", 1),
    ("P012", "Livon", "Livon Serum", "100 ml", "Personal care", 180, 144, "piece", 1),
    ("P013", "Livon", "Livon Serum", "50 ml", "Personal care", 105, 84, "piece", 1),
    ("P014", "Set Wet", "Set Wet Hair Gel", "250 g", "Personal care", 125, 100, "piece", 1),
    ("P015", "Set Wet", "Set Wet Deodorant", "150 ml", "Personal care", 220, 176, "piece", 1),
    ("P016", "Parachute", "Parachute Hair Cream", "100 g", "Personal care", 95, 76, "piece", 1),
    ("P017", "Nihar", "Nihar Naturals Coconut Oil", "200 ml", "Coconut oil", 95, 76, "piece", 1),
    ("P018", "Nihar", "Nihar Naturals Coconut Oil", "500 ml", "Coconut oil", 185, 148, "piece", 1),
    ("P019", "Saffola", "Saffola Honey", "500 g", "Foods", 225, 180, "piece", 1),
    ("P020", "Saffola", "Saffola Peanut Butter", "340 g", "Foods", 250, 200, "piece", 1),
)


@pytest.fixture(scope="session")
def catalogue() -> list[Product]:
    return [
        Product(
            sku_id=sku, brand=brand, product_name=name, pack_size_raw=pack,
            category=category, mrp=Money.from_rupees(mrp),
            billing_price=Money.from_rupees(price), selling_unit=unit, moq_units=moq,
        )
        for sku, brand, name, pack, category, mrp, price, unit, moq in _PRODUCT_ROWS
    ]


@pytest.fixture(scope="session")
def by_sku(catalogue: list[Product]) -> dict[str, Product]:
    return {p.sku_id: p for p in catalogue}


@pytest.fixture
def clock() -> FrozenClock:
    return FrozenClock(now=NOW, as_of=DATA_AS_OF)


@pytest.fixture(scope="session")
def rec_config():
    from app.config import get_settings

    return load_config(get_settings().recommendation_weights_path)


@pytest.fixture
def retailer() -> Retailer:
    """R043 Sai Kirana Store -- the primary demo retailer. Distributor D005 holds
    P006/P007/P010 out of stock and P003/P017 low, so one call can exercise the
    out-of-stock, stock-constraint and trade-up paths against real data."""
    return Retailer(
        retailer_id="R043", name="Sai Kirana Store", city="Delhi", state="Delhi",
        preferred_language=Language.HINDI, outlet_type="Kirana", segment="Medium",
        distributor_id="D005", synthetic_contact_id="TEST-0043",
        estimated_monthly_sales_inr=120_000,
    )


@pytest.fixture
def preferences() -> RetailerPreferences:
    return RetailerPreferences(
        retailer_id="R043",
        preferred_calling_window=CallingWindow.parse("17:00-19:00"),
        preferred_language=Language.HINDI,
        preferred_brands=("Parachute", "Saffola"),
        purchase_frequency_days=5,
        typical_order_value_inr=10_512,
        opportunity=Opportunity(
            kind=OpportunityType.TRADE_UP,
            raw="Parachute 200 ml to 500 ml trade-up",
            target_sku_ids=("P001",), from_sku_ids=("P002",),
            target_brands=("Parachute",),
        ),
        do_not_call=False,
    )


@pytest.fixture
def dnc_preferences(preferences: RetailerPreferences) -> RetailerPreferences:
    """R001 Sharma Traders carries Do_Not_Call_Flag = Yes in the real dataset."""
    import dataclasses

    return dataclasses.replace(preferences, retailer_id="R001", do_not_call=True)


def make_record(
    sku_id: str, *, last: int, previous: int, monthly: int, days_since: int,
    retailer_id: str = "R043",
) -> PurchaseRecord:
    return PurchaseRecord(
        transaction_id=f"T-{sku_id}", retailer_id=retailer_id, sku_id=sku_id,
        order_date=DATA_AS_OF - dt.timedelta(days=days_since),
        last_order_quantity_units=last, previous_order_quantity_units=previous,
        average_monthly_quantity_units=monthly, days_since_last_order=days_since,
    )


def make_snapshot(
    sku_id: str, units: int, status: StockStatus = StockStatus.AVAILABLE,
    *, distributor_id: str = "D005", last_updated: dt.date = DATA_AS_OF,
) -> InventorySnapshot:
    return InventorySnapshot(
        distributor_id=distributor_id, sku_id=sku_id, available_stock_units=units,
        stock_status=status, last_updated=last_updated,
    )
