"""Order validation rules.

Pure functions over domain objects: no database, no clock of their own, no HTTP. The
caller supplies ``as_of`` so the dataset's internal today governs stock freshness.

These are the checks that stand between a model's suggestion and a committed order.
Every one of them is also reachable from a tool call the agent can make, so each must
be safe to run on untrusted arguments.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import datetime as dt

from app.domain.entities.inventory_snapshot import InventorySnapshot
from app.domain.entities.order import Order, OrderLine
from app.domain.entities.product import Product
from app.domain.enums import StockStatus
from app.domain.exceptions import (
    InsufficientStock,
    InventoryUnavailable,
    MOQNotSatisfied,
    PriceOverrideRejected,
    ProductOutOfStock,
)


@dataclass(frozen=True, slots=True)
class LineValidation:
    """Outcome for one line. ``available_units`` is reported so the agent can say the
    true number instead of a vague "not enough"."""

    sku_id: str
    requested_units: int
    ok: bool
    error_code: str | None = None
    message: str | None = None
    available_units: int | None = None
    stock_status: StockStatus = StockStatus.UNKNOWN
    snapshot_age_days: int | None = None

    @property
    def needs_retailer_decision(self) -> bool:
        return not self.ok


@dataclass(frozen=True, slots=True)
class OrderValidation:
    order_id: str
    ok: bool
    lines: tuple[LineValidation, ...] = field(default_factory=tuple)
    blocking_codes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def failed_lines(self) -> tuple[LineValidation, ...]:
        return tuple(line for line in self.lines if not line.ok)


def check_moq(product: Product, units: int) -> None:
    """Minimum order quantity.

    Every SKU in the supplied catalogue has ``MOQ_Units = 1``, so this never binds on
    this dataset. It is implemented and unit-tested anyway: MOQ is real in Marico's
    actual trade terms, a future catalogue will carry values above 1, and a validation
    gap that only appears when the data changes is the kind that ships.
    """
    if units < product.moq_units:
        raise MOQNotSatisfied(
            f"{product.display_name} has a minimum order quantity of {product.moq_units}",
            sku_id=product.sku_id,
            requested_units=units,
            moq_units=product.moq_units,
        )


def check_stock(
    snapshot: InventorySnapshot | None,
    units: int,
    *,
    as_of: dt.date,
    max_age_days: int,
    sku_display: str = "",
) -> None:
    """Validate a requested quantity against the retailer's own distributor stock.

    Refuses rather than silently trimming. Presenting the real available number and
    asking the retailer to decide is the required behaviour (Call_Scenarios CS13);
    quietly reducing 50 units to 6 would mean the retailer confirms an order they never
    agreed to.
    """
    if snapshot is None:
        raise InventoryUnavailable(
            f"no inventory snapshot for {sku_display or 'this SKU'} at this distributor",
            sku_display=sku_display,
        )
    if snapshot.is_stale(as_of, max_age_days):
        raise InventoryUnavailable(
            f"stock snapshot for {sku_display or snapshot.sku_id} is "
            f"{snapshot.age_days(as_of)} days old; availability cannot be confirmed",
            sku_id=snapshot.sku_id,
            snapshot_age_days=snapshot.age_days(as_of),
        )
    if not snapshot.stock_status.is_orderable or snapshot.available_stock_units <= 0:
        raise ProductOutOfStock(
            f"{sku_display or snapshot.sku_id} is out of stock at distributor "
            f"{snapshot.distributor_id}",
            sku_id=snapshot.sku_id,
            distributor_id=snapshot.distributor_id,
        )
    if units > snapshot.available_stock_units:
        raise InsufficientStock(
            f"only {snapshot.available_stock_units} "
            f"{'unit' if snapshot.available_stock_units == 1 else 'units'} of "
            f"{sku_display or snapshot.sku_id} "
            f"{'is' if snapshot.available_stock_units == 1 else 'are'} available",
            sku_id=snapshot.sku_id,
            requested_units=units,
            available_units=snapshot.available_stock_units,
        )


def check_price_integrity(line: OrderLine, product: Product) -> None:
    """A line's price must be the catalogue billing price.

    The agent has no pricing authority. This is the backstop behind that: even if a
    line were constructed with an altered price -- by a bug, or by a tool argument that
    slipped through -- it cannot reach submission (Call_Scenarios CS08).
    """
    if line.unit_price != product.billing_price:
        raise PriceOverrideRejected(
            f"line price for {product.display_name} does not match the catalogue "
            f"billing price",
            sku_id=product.sku_id,
            line_price_paise=line.unit_price.paise,
            catalogue_price_paise=product.billing_price.paise,
        )


def validate_order(
    order: Order,
    *,
    products: dict[str, Product],
    snapshots: dict[str, InventorySnapshot | None],
    as_of: dt.date,
    max_age_days: int,
) -> OrderValidation:
    """Revalidate every line. Called when the retailer asks, and again at submission.

    Collects all failures rather than stopping at the first, so the agent can describe
    the whole problem in one turn instead of dragging the retailer through a sequence
    of single-line rejections.
    """
    results: list[LineValidation] = []
    blocking: list[str] = []

    for line in order.lines:
        product = products.get(line.sku_id)
        snapshot = snapshots.get(line.sku_id)
        if product is None:
            results.append(LineValidation(
                sku_id=line.sku_id, requested_units=line.quantity_units, ok=False,
                error_code="PRODUCT_NOT_FOUND",
                message=f"{line.sku_id} is no longer in the catalogue",
            ))
            blocking.append("PRODUCT_NOT_FOUND")
            continue

        try:
            check_price_integrity(line, product)
            check_moq(product, line.quantity_units)
            check_stock(
                snapshot, line.quantity_units, as_of=as_of,
                max_age_days=max_age_days, sku_display=product.display_name,
            )
        except (
            PriceOverrideRejected, MOQNotSatisfied, InventoryUnavailable,
            ProductOutOfStock, InsufficientStock,
        ) as error:
            results.append(LineValidation(
                sku_id=line.sku_id, requested_units=line.quantity_units, ok=False,
                error_code=error.code, message=error.message,
                available_units=snapshot.available_stock_units if snapshot else None,
                stock_status=snapshot.stock_status if snapshot else StockStatus.UNKNOWN,
                snapshot_age_days=snapshot.age_days(as_of) if snapshot else None,
            ))
            blocking.append(error.code)
            continue

        results.append(LineValidation(
            sku_id=line.sku_id, requested_units=line.quantity_units, ok=True,
            available_units=snapshot.available_stock_units if snapshot else None,
            stock_status=snapshot.stock_status if snapshot else StockStatus.UNKNOWN,
            snapshot_age_days=snapshot.age_days(as_of) if snapshot else None,
        ))

    return OrderValidation(
        order_id=order.order_id,
        ok=not blocking,
        lines=tuple(results),
        blocking_codes=tuple(dict.fromkeys(blocking)),
    )


def max_orderable_units(
    snapshot: InventorySnapshot | None, *, as_of: dt.date, max_age_days: int
) -> int:
    """How many units could be ordered right now. 0 when unknown -- never optimistic."""
    if snapshot is None or snapshot.is_stale(as_of, max_age_days):
        return 0
    if not snapshot.stock_status.is_orderable:
        return 0
    return max(snapshot.available_stock_units, 0)
