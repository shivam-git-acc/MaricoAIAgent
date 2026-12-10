"""Retailer context assembly.

Two responsibilities that must not be separated: loading the retailer's context, and
deciding how much of it may be disclosed. A context object that always carries full
purchase history leaks it the moment a model is asked who it is talking to, so
redaction happens here, at assembly, not at presentation.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.application.ports.repositories import (
    InventoryRepository,
    ProductRepository,
    PurchaseHistoryRepository,
    RetailerRepository,
)
from app.clock import Clock
from app.domain.entities import (
    CallEligibility,
    PurchaseRecord,
    Retailer,
    RetailerPreferences,
)
from app.domain.exceptions import RetailerNotFound
from app.domain.rules.dnc_rules import evaluate_eligibility
from app.domain.value_objects import Money


@dataclass(frozen=True, slots=True)
class PurchaseLine:
    sku_id: str
    display_name: str
    brand: str
    category: str
    selling_unit: str
    last_order_quantity_units: int
    previous_order_quantity_units: int
    average_monthly_quantity_units: int
    days_since_last_order: int
    due_ratio: float
    quantity_trend: str
    available_stock_units: int | None
    stock_status: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "sku_id": self.sku_id,
            "product": self.display_name,
            "last_order_quantity_units": self.last_order_quantity_units,
            "previous_order_quantity_units": self.previous_order_quantity_units,
            "average_monthly_quantity_units": self.average_monthly_quantity_units,
            "days_since_last_order": self.days_since_last_order,
            "due_ratio": round(self.due_ratio, 2),
            "quantity_trend": self.quantity_trend,
            "available_stock_units": self.available_stock_units,
            "stock_status": self.stock_status,
            "selling_unit": self.selling_unit,
        }


@dataclass(frozen=True, slots=True)
class RetailerContext:
    retailer: Retailer
    preferences: RetailerPreferences | None
    eligibility: CallEligibility
    purchase_lines: tuple[PurchaseLine, ...] = field(default_factory=tuple)
    basket_max_monthly: int = 0

    @property
    def distributor_id(self) -> str:
        return self.retailer.distributor_id

    @property
    def reorder_due_count(self) -> int:
        return sum(1 for line in self.purchase_lines if line.due_ratio >= 1.0)

    # --- the retailer's own past quantities ------------------------------
    # Satisfies OrderService's HistoryQuantities protocol, which is how "pichhli baar
    # jitna bhej do" becomes a number. Structural, not inherited: the order service
    # knows nothing about this class.

    def _line(self, sku_id: str) -> PurchaseLine | None:
        return next((line for line in self.purchase_lines if line.sku_id == sku_id), None)

    def last_order_units(self, sku_id: str) -> int | None:
        line = self._line(sku_id)
        return line.last_order_quantity_units if line else None

    def previous_order_units(self, sku_id: str) -> int | None:
        line = self._line(sku_id)
        return line.previous_order_quantity_units if line else None

    def average_monthly_units(self, sku_id: str) -> int | None:
        line = self._line(sku_id)
        return line.average_monthly_quantity_units if line else None

    def profile_dict(self, *, disclose: bool) -> dict[str, Any]:
        """What the agent is told about the retailer.

        Before identity is confirmed this is reduced to the outlet name and language --
        enough to greet someone and ask whether they are the right person, and nothing
        that would be a disclosure if they are not (Call_Scenarios CS15).
        """
        base: dict[str, Any] = {
            "retailer_id": self.retailer.retailer_id,
            "outlet_name": self.retailer.name,
            "address_name": self.retailer.honorific_name,
            "city": self.retailer.city,
            "preferred_language": self.retailer.preferred_language.value,
            "identity_confirmed": disclose,
        }
        if not disclose:
            base["disclosure_note"] = (
                "Identity is not yet confirmed. Do not discuss purchase history, "
                "brands, past orders or any account detail until the person confirms "
                "they are from this outlet."
            )
            return base

        base.update({
            "state": self.retailer.state,
            "outlet_type": self.retailer.outlet_type,
            "segment": self.retailer.segment,
            "distributor_id": self.retailer.distributor_id,
        })
        if self.preferences is not None:
            base.update({
                "preferred_brands": list(self.preferences.preferred_brands),
                "purchase_frequency_days": self.preferences.purchase_frequency_days,
                "typical_order_value_inr": self.preferences.typical_order_value_inr,
                "preferred_calling_window": (
                    str(self.preferences.preferred_calling_window)
                    if self.preferences.preferred_calling_window else None
                ),
                "opportunity_kind": self.preferences.opportunity.kind.value,
                "opportunity_note": self.preferences.opportunity.raw,
            })
        return base

    def purchase_summary(self, *, disclose: bool, limit: int = 10) -> list[dict[str, Any]]:
        if not disclose:
            return []
        ordered = sorted(self.purchase_lines, key=lambda line: -line.due_ratio)
        return [line.to_dict() for line in ordered[:limit]]


class RetailerContextService:
    def __init__(
        self,
        retailers: RetailerRepository,
        products: ProductRepository,
        history: PurchaseHistoryRepository,
        inventory: InventoryRepository,
        clock: Clock,
    ) -> None:
        self._retailers = retailers
        self._products = products
        self._history = history
        self._inventory = inventory
        self._clock = clock

    async def get(self, retailer_id: str, *, with_history: bool = True) -> RetailerContext:
        retailer = await self._retailers.get(retailer_id)
        if retailer is None:
            raise RetailerNotFound(f"no retailer {retailer_id!r}", retailer_id=retailer_id)

        preferences = await self._retailers.get_preferences(retailer_id)
        eligibility = (
            evaluate_eligibility(retailer, preferences,
                                 now_local=self._clock.now_ist().time())
            if preferences is not None
            else CallEligibility(retailer_id=retailer_id, callable=True,
                                 warnings=("no preference row for this retailer",))
        )

        lines: tuple[PurchaseLine, ...] = ()
        basket_max = 0
        if with_history:
            records = list(await self._history.for_retailer(retailer_id))
            lines, basket_max = await self._build_lines(retailer, preferences, records)

        return RetailerContext(
            retailer=retailer, preferences=preferences, eligibility=eligibility,
            purchase_lines=lines, basket_max_monthly=basket_max,
        )

    async def _build_lines(
        self,
        retailer: Retailer,
        preferences: RetailerPreferences | None,
        records: list[PurchaseRecord],
    ) -> tuple[tuple[PurchaseLine, ...], int]:
        if not records:
            return (), 0
        sku_ids = [record.sku_id for record in records]
        products = await self._products.get_many(sku_ids)
        snapshots = await self._inventory.get_many(retailer.distributor_id, sku_ids)
        frequency = preferences.effective_frequency_days if preferences else 30
        basket_max = max(
            (record.average_monthly_quantity_units for record in records), default=0
        )

        lines: list[PurchaseLine] = []
        for record in records:
            product = products.get(record.sku_id)
            if product is None:
                continue  # a SKU that left the catalogue is not discussable
            snapshot = snapshots.get(record.sku_id)
            lines.append(PurchaseLine(
                sku_id=record.sku_id,
                display_name=product.display_name,
                brand=product.brand,
                category=product.category,
                selling_unit=product.selling_unit,
                last_order_quantity_units=record.last_order_quantity_units,
                previous_order_quantity_units=record.previous_order_quantity_units,
                average_monthly_quantity_units=record.average_monthly_quantity_units,
                days_since_last_order=record.days_since_last_order,
                due_ratio=record.due_ratio(frequency),
                quantity_trend=record.quantity_trend,
                available_stock_units=snapshot.available_stock_units if snapshot else None,
                stock_status=snapshot.stock_status.value if snapshot else "UNKNOWN",
            ))
        return tuple(lines), basket_max

    async def call_priority(self, context: RetailerContext) -> dict[str, Any]:
        """Why this retailer, now.

        This answers the challenge's "when to call a retailer" question with the data
        rather than with prose, and it is what the console's call queue ranks on.
        Deliberately simple and inspectable: due count, overdue depth, and the value at
        stake, with DNC as a gate rather than a term.
        """
        if not context.eligibility.callable:
            return {
                "callable": False,
                "reason": context.eligibility.blocking_reason,
                "priority_score": 0.0,
            }

        due_lines = [line for line in context.purchase_lines if line.due_ratio >= 1.0]
        orderable_due = [
            line for line in due_lines
            if line.stock_status in {"AVAILABLE", "LOW_STOCK"}
        ]
        max_overdue = max((line.due_ratio for line in context.purchase_lines), default=0.0)
        typical_value = (
            context.preferences.typical_order_value_inr if context.preferences else 0
        )

        # Normalised so the three terms are comparable; weights stated here rather
        # than hidden, because an operator should be able to argue with them.
        due_term = min(len(orderable_due) / 5.0, 1.0)
        depth_term = min(max_overdue / 2.0, 1.0)
        value_term = min(typical_value / 20_000.0, 1.0)
        score = 0.5 * due_term + 0.2 * depth_term + 0.3 * value_term

        return {
            "callable": True,
            "priority_score": round(score, 4),
            "reorder_due_count": len(due_lines),
            "orderable_due_count": len(orderable_due),
            "max_due_ratio": round(max_overdue, 2),
            "typical_order_value_inr": typical_value,
            "value_at_stake_display": Money.from_rupees(typical_value).to_display(),
            "within_calling_window": context.eligibility.within_calling_window,
            "warnings": list(context.eligibility.warnings),
            "explanation": (
                f"{len(orderable_due)} of {len(context.purchase_lines)} regularly "
                f"purchased SKUs are at or past their usual reorder interval and are "
                f"in stock at distributor {context.distributor_id}; this retailer "
                f"typically orders "
                f"{Money.from_rupees(typical_value).to_display()}."
            ),
        }
