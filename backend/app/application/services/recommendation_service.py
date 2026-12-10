"""Recommendation assembly.

Builds the three candidate kinds from the retailer's own data, filters them against
their own distributor's stock, and ranks them. The scoring lives in
``domain/rules/recommendation_rules.py``; this service's job is to gather the inputs
correctly and to apply the rules in the right order.

The one ordering that matters: stock filtering happens inside ``select_final``, after
scoring but before the per-kind caps, so an out-of-stock SKU can neither be offered nor
consume the single cross-sell slot.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.application.ports.repositories import (
    InventoryRepository,
    ProductRepository,
    PurchaseHistoryRepository,
)
from app.application.services.retailer_context_service import RetailerContext
from app.clock import Clock
from app.config import Settings
from app.domain.entities import InventorySnapshot, Product, PurchaseRecord
from app.domain.enums import OpportunityType
from app.domain.rules.recommendation_rules import (
    RecommendationCandidate,
    load_config,
    score_discovery,
    score_opportunity,
    score_replenishment,
    select_final,
)
from app.domain.value_objects import Money


@dataclass(frozen=True, slots=True)
class Recommendation:
    sku_id: str
    product_name: str
    pack_size: str
    display_name: str
    opportunity_type: OpportunityType
    score: float
    reason_codes: tuple[str, ...]
    explanation: str
    facts: dict[str, Any]
    available_stock_units: int | None
    stock_status: str
    max_orderable_units: int
    unit_price_inr: str
    unit_price_paise: int
    selling_unit: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "sku_id": self.sku_id,
            "product_name": self.product_name,
            "pack_size": self.pack_size,
            "display_name": self.display_name,
            "type": self.opportunity_type.value,
            "score": self.score,
            "reason_codes": list(self.reason_codes),
            "explanation": self.explanation,
            "facts": self.facts,
            "available_stock_units": self.available_stock_units,
            "stock_status": self.stock_status,
            "max_orderable_units": self.max_orderable_units,
            "unit_price_inr": self.unit_price_inr,
            "selling_unit": self.selling_unit,
        }


class RecommendationService:
    def __init__(
        self,
        products: ProductRepository,
        history: PurchaseHistoryRepository,
        inventory: InventoryRepository,
        clock: Clock,
        settings: Settings,
    ) -> None:
        self._products = products
        self._history = history
        self._inventory = inventory
        self._clock = clock
        self._settings = settings

    async def for_retailer(
        self, context: RetailerContext, *, limit: int | None = None
    ) -> list[Recommendation]:
        preferences = context.preferences
        if preferences is None:
            return []   # no frequency, no opportunity: nothing defensible to say

        catalogue = list(await self._products.all())
        by_sku = {product.sku_id: product for product in catalogue}
        records = list(await self._history.for_retailer(context.retailer.retailer_id))
        purchased_sku_ids = frozenset(record.sku_id for record in records)
        purchased_categories = frozenset(
            by_sku[record.sku_id].category
            for record in records if record.sku_id in by_sku
        )
        config = load_config(self._settings.recommendation_weights_path)
        basket_max = max(
            (record.average_monthly_quantity_units for record in records), default=0
        )

        # One batched lookup over the whole catalogue: 20 SKUs, so this is cheaper than
        # per-candidate queries and keeps every candidate's stock state consistent.
        snapshots = await self._inventory.get_many(
            context.distributor_id, [product.sku_id for product in catalogue]
        )

        candidates: list[RecommendationCandidate] = []

        for record in records:
            product = by_sku.get(record.sku_id)
            if product is None:
                continue
            candidates.append(score_replenishment(
                product=product, record=record, preferences=preferences,
                snapshot=snapshots.get(record.sku_id), basket_max_monthly=basket_max,
                config=config,
            ))

        candidates.extend(self._opportunity_candidates(
            context=context, catalogue=catalogue, by_sku=by_sku, records=records,
            purchased_sku_ids=purchased_sku_ids,
            purchased_categories=purchased_categories,
            snapshots=snapshots, config=config,
        ))

        candidates.extend(await self._discovery_candidates(
            preferences=preferences, catalogue=catalogue,
            purchased_sku_ids=purchased_sku_ids,
            purchased_categories=purchased_categories,
            snapshots=snapshots, config=config,
        ))

        chosen = select_final(candidates, config)
        if limit is not None:
            chosen = chosen[:limit]
        return [self._to_recommendation(c, by_sku, snapshots) for c in chosen]

    async def _discovery_candidates(
        self, *, preferences: Any, catalogue: list[Product],
        purchased_sku_ids: frozenset[str], purchased_categories: frozenset[str],
        snapshots: dict[str, InventorySnapshot], config: Any,
    ) -> list[RecommendationCandidate]:
        """Products this retailer does not buy, ranked by what the market does buy.

        Runs for every retailer, including the twenty-three whose workbook row says
        "No clear opportunity" -- that line means no *named* opportunity, not that the
        retailer should never be told about anything outside their own history. Each
        retailer buys ten of the twenty SKUs, so there is always a pool, and the
        justification is a fact from the data rather than an invented one.
        """
        if not config.discovery_weights:
            return []
        demand = await self._history.demand_by_sku()
        if not demand:
            return []
        total_retailers = await self._history.retailer_count()
        peak_monthly = max((mean for _, mean in demand.values()), default=0.0)

        return [
            score_discovery(
                product=product, preferences=preferences,
                snapshot=snapshots.get(product.sku_id),
                purchased_categories=purchased_categories,
                peer_retailers=demand[product.sku_id][0],
                peer_mean_monthly=demand[product.sku_id][1],
                total_retailers=total_retailers,
                peak_mean_monthly=peak_monthly,
                config=config,
            )
            for product in catalogue
            if product.sku_id not in purchased_sku_ids and product.sku_id in demand
        ]

    def _opportunity_candidates(
        self, *, context: RetailerContext, catalogue: list[Product],
        by_sku: dict[str, Product], records: list[PurchaseRecord],
        purchased_sku_ids: frozenset[str], purchased_categories: frozenset[str],
        snapshots: dict[str, InventorySnapshot], config: Any,
    ) -> list[RecommendationCandidate]:
        preferences = context.preferences
        assert preferences is not None
        opportunity = preferences.opportunity
        if not opportunity.is_actionable:
            # "No clear opportunity" for 23 of the 100 retailers. Offering nothing is
            # the correct behaviour; a pitch with no basis is worse than a short call.
            return []

        out: list[RecommendationCandidate] = []
        records_by_sku = {record.sku_id: record for record in records}

        if opportunity.kind is OpportunityType.TRADE_UP:
            # Only pitch the bigger pack to someone who actually buys the smaller one.
            buys_source = [
                sku for sku in opportunity.from_sku_ids if sku in purchased_sku_ids
            ]
            if not buys_source:
                return []
            source_record = records_by_sku[buys_source[0]]
            for target_sku in opportunity.target_sku_ids:
                target = by_sku.get(target_sku)
                if target is None:
                    continue
                if target_sku in purchased_sku_ids:
                    # They already stock the larger pack, so there is nothing to trade
                    # up to. Asking "have you considered the 500 ml?" of a retailer who
                    # orders it every month is precisely how an agent sounds scripted,
                    # and the replenishment pass already covers that SKU properly.
                    continue
                out.append(score_opportunity(
                    product=target, opportunity=opportunity, preferences=preferences,
                    snapshot=snapshots.get(target_sku),
                    purchased_sku_ids=purchased_sku_ids,
                    purchased_categories=purchased_categories,
                    kind=OpportunityType.TRADE_UP, config=config,
                    source_record=source_record,
                ))
            return out

        if opportunity.kind is OpportunityType.REPLENISHMENT:
            # A replenishment cue for something they already buy is already covered by
            # the replenishment pass. The cue only adds a candidate where the retailer
            # does not yet buy it -- in which case it is genuinely new to them.
            for target_sku in opportunity.target_sku_ids:
                target = by_sku.get(target_sku)
                if target is None or target_sku in purchased_sku_ids:
                    continue
                out.append(score_opportunity(
                    product=target, opportunity=opportunity, preferences=preferences,
                    snapshot=snapshots.get(target_sku),
                    purchased_sku_ids=purchased_sku_ids,
                    purchased_categories=purchased_categories,
                    kind=OpportunityType.CROSS_SELL, config=config,
                ))
            return out

        # CROSS_SELL: named SKUs first, then the named brands/categories as a fallback.
        named = [
            by_sku[sku] for sku in opportunity.target_sku_ids
            if sku in by_sku and sku not in purchased_sku_ids
        ]
        pool = named or [
            product for product in catalogue
            if product.sku_id not in purchased_sku_ids
            and (
                product.brand in opportunity.target_brands
                or product.category in opportunity.target_categories
            )
        ]
        for product in pool:
            out.append(score_opportunity(
                product=product, opportunity=opportunity, preferences=preferences,
                snapshot=snapshots.get(product.sku_id),
                purchased_sku_ids=purchased_sku_ids,
                purchased_categories=purchased_categories,
                kind=OpportunityType.CROSS_SELL, config=config,
            ))
        return out

    def _to_recommendation(
        self,
        candidate: RecommendationCandidate,
        by_sku: dict[str, Product],
        snapshots: dict[str, InventorySnapshot],
    ) -> Recommendation:
        from app.domain.rules.order_rules import max_orderable_units

        product = by_sku[candidate.sku_id]
        snapshot = snapshots.get(candidate.sku_id)
        return Recommendation(
            sku_id=candidate.sku_id,
            product_name=candidate.product_name,
            pack_size=candidate.pack_size,
            display_name=product.display_name,
            opportunity_type=candidate.opportunity_type,
            score=candidate.score,
            reason_codes=tuple(code.value for code in candidate.reason_codes),
            explanation=candidate.explanation,
            facts=dict(candidate.facts),
            available_stock_units=candidate.available_stock_units,
            stock_status=candidate.stock_status.value,
            max_orderable_units=max_orderable_units(
                snapshot, as_of=self._clock.as_of(),
                max_age_days=self._settings.stock_snapshot_max_age_days,
            ),
            unit_price_inr=Money(candidate.unit_price_paise).to_display(),
            unit_price_paise=candidate.unit_price_paise,
            selling_unit=candidate.selling_unit,
        )
