"""Deterministic, explainable recommendation scoring.

Why rules and not a model: the workbook carries no outcome labels. Nothing in it records
whether a suggestion was ever accepted, so there is no target variable; a recommender
"trained" on 1,000 synthetic rows would just be these same assumptions with the
provenance hidden. Rules keep the reasoning inspectable, which is also what lets the
console show *why* each product was offered.

Three candidate kinds, kept strictly separate:

    REPLENISHMENT   a SKU this retailer already buys, approaching its usual reorder time
    TRADE_UP        a larger pack of a product they already buy
    CROSS_SELL      a product they do not buy, justified by an explicit opportunity or
                    by brand/category affinity

Hard rules that are not negotiable by score:

* Out-of-stock at the retailer's own distributor is a filter, not a penalty. An
  unavailable SKU is never offered as orderable.
* ``Do_Not_Call`` is an eligibility gate upstream of scoring, never a ranking feature.
* Purchase history is what the retailer bought *in*. It never licenses a claim about
  what is on their shelf now. Reason codes say "approaching reorder interval", never
  "you have run out".
* "No clear opportunity" produces no cross-sell. Silence is a valid output.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from app.domain.entities.inventory_snapshot import InventorySnapshot
from app.domain.entities.product import Product
from app.domain.entities.purchase_record import PurchaseRecord
from app.domain.entities.retailer import Opportunity, RetailerPreferences
from app.domain.enums import OpportunityType, ReasonCode, StockStatus


# --- configuration ------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class RecommendationConfig:
    replenishment_weights: Mapping[str, float]
    opportunity_weights: Mapping[str, float]
    discovery_weights: Mapping[str, float]
    bands: Mapping[str, float]
    limits: Mapping[str, float]
    overdue_confidence_decay: float

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> RecommendationConfig:
        return cls(
            replenishment_weights=dict(data["replenishment"]),
            opportunity_weights=dict(data["opportunity"]),
            discovery_weights=dict(data.get("discovery") or {}),
            bands=dict(data["due_ratio_bands"]),
            limits=dict(data["limits"]),
            overdue_confidence_decay=float(data.get("overdue_confidence_decay", 1.0)),
        )

    def validate(self) -> None:
        for name, weights in (
            ("replenishment", self.replenishment_weights),
            ("opportunity", self.opportunity_weights),
        ):
            total = sum(weights.values())
            if abs(total - 1.0) > 1e-6:
                raise ValueError(f"{name} weights must sum to 1.0, got {total:.4f}")


@lru_cache(maxsize=4)
def load_config(path: Path) -> RecommendationConfig:
    with Path(path).open("r", encoding="utf-8") as handle:
        config = RecommendationConfig.from_mapping(yaml.safe_load(handle))
    config.validate()
    return config


# --- feature scoring ----------------------------------------------------------
def due_score(due_ratio: float, bands: Mapping[str, float]) -> float:
    """Map a due ratio onto 0-1 with a ceiling, so overdue items do not all tie at 1.0."""
    not_yet, approaching, likely = (
        bands["not_yet_due"], bands["approaching"], bands["likely_due"],
    )
    ceil_not_yet = bands["score_not_yet_due_max"]
    ceil_approaching = bands["score_approaching_max"]
    ceil_likely = bands["score_likely_due_max"]

    if due_ratio <= 0:
        return 0.0
    if due_ratio < not_yet:
        return ceil_not_yet * (due_ratio / not_yet)
    if due_ratio < approaching:
        span = (due_ratio - not_yet) / max(approaching - not_yet, 1e-9)
        return ceil_not_yet + (ceil_approaching - ceil_not_yet) * span
    if due_ratio <= likely:
        span = (due_ratio - approaching) / max(likely - approaching, 1e-9)
        return ceil_approaching + (ceil_likely - ceil_approaching) * span
    return ceil_likely


def recency_confidence(due_ratio: float, bands: Mapping[str, float], decay: float) -> float:
    """Confidence that the historical interval still describes this retailer.

    A SKU last bought at four times its usual interval may simply have been dropped
    from the range. Decaying confidence keeps such items from crowding out genuinely
    due ones, without hiding them.
    """
    cap = bands["likely_due"]
    if due_ratio <= cap:
        return 1.0
    return 1.0 / (1.0 + decay * (due_ratio - cap))


def normalised_demand(average_monthly_units: int, basket_max: int) -> float:
    if basket_max <= 0:
        return 0.0
    return min(max(average_monthly_units / basket_max, 0.0), 1.0)


def weighted_score(
    features: Mapping[str, float | None], weights: Mapping[str, float]
) -> tuple[float, tuple[str, ...]]:
    """Weighted sum, redistributing the weight of unavailable (None) features.

    Scoring a missing feature as zero would silently punish a candidate for a data gap.
    Redistributing keeps the score comparable and records which features were missing.
    """
    available = {k: v for k, v in features.items() if v is not None}
    missing = tuple(sorted(k for k, v in features.items() if v is None))
    usable_weight = sum(weights.get(k, 0.0) for k in available)
    if usable_weight <= 0:
        return 0.0, missing
    score = sum(weights.get(k, 0.0) * float(v) for k, v in available.items())
    return min(score / usable_weight, 1.0), missing


# --- candidates ---------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class RecommendationCandidate:
    """A scored suggestion, carrying everything needed to justify it out loud.

    ``facts`` holds the data points behind the suggestion -- last order quantity, days
    since, available stock. The agent phrases the sentence in the retailer's language
    from these facts; it is not given a pre-written sentence to translate, and it has
    no licence to state a number that is not here.
    """

    sku_id: str
    product_name: str
    pack_size: str
    opportunity_type: OpportunityType
    score: float
    reason_codes: tuple[ReasonCode, ...]
    explanation: str
    facts: Mapping[str, Any] = field(default_factory=dict)
    available_stock_units: int | None = None
    stock_status: StockStatus = StockStatus.UNKNOWN
    unit_price_paise: int = 0
    selling_unit: str = "piece"
    missing_features: tuple[str, ...] = ()

    @property
    def is_orderable(self) -> bool:
        return self.stock_status.is_orderable and (self.available_stock_units or 0) > 0


def score_replenishment(
    *,
    product: Product,
    record: PurchaseRecord,
    preferences: RetailerPreferences,
    snapshot: InventorySnapshot | None,
    basket_max_monthly: int,
    config: RecommendationConfig,
) -> RecommendationCandidate:
    ratio = record.due_ratio(preferences.effective_frequency_days)
    bands = config.bands

    raw_due = due_score(ratio, bands)
    confidence = recency_confidence(ratio, bands, config.overdue_confidence_decay)
    # Confidence scales the due signal instead of being scored alongside it. A SKU last
    # bought at four times its usual interval is probably no longer in the retailer's
    # range; its due ramp is saturated but its evidence is weak, and those are not two
    # separate positives to be added together.
    d_score = raw_due * confidence
    demand = normalised_demand(record.average_monthly_quantity_units, basket_max_monthly)
    stock_feature = snapshot.stock_status.availability_score if snapshot else None

    score, missing = weighted_score(
        {
            "due_score": d_score,
            "historical_demand": demand,
            "stock_availability": stock_feature,
        },
        config.replenishment_weights,
    )

    reasons: list[ReasonCode] = [ReasonCode.PURCHASE_HISTORY]
    if ratio > bands["likely_due"]:
        reasons.append(ReasonCode.REORDER_OVERDUE)
    elif ratio >= bands["approaching"]:
        reasons.append(ReasonCode.REORDER_DUE)
    elif ratio >= bands["not_yet_due"]:
        reasons.append(ReasonCode.REORDER_APPROACHING)
    if demand >= 0.75:
        reasons.append(ReasonCode.HIGH_HISTORICAL_DEMAND)
    if snapshot is not None:
        reasons.append(
            ReasonCode.LOW_STOCK_LIMITED if snapshot.is_constrained else ReasonCode.IN_STOCK
        )

    explanation = (
        f"Last ordered {record.last_order_quantity_units} "
        f"{product.unit_label(record.last_order_quantity_units)} "
        f"{record.days_since_last_order} days ago; this retailer reorders roughly every "
        f"{preferences.effective_frequency_days} days "
        f"(due ratio {ratio:.2f})."
    )

    return RecommendationCandidate(
        sku_id=product.sku_id,
        product_name=product.product_name,
        pack_size=product.pack_size_raw,
        opportunity_type=OpportunityType.REPLENISHMENT,
        score=round(score, 4),
        reason_codes=tuple(reasons),
        explanation=explanation,
        facts={
            "last_order_quantity_units": record.last_order_quantity_units,
            "previous_order_quantity_units": record.previous_order_quantity_units,
            "average_monthly_quantity_units": record.average_monthly_quantity_units,
            "days_since_last_order": record.days_since_last_order,
            "purchase_frequency_days": preferences.effective_frequency_days,
            "due_ratio": round(ratio, 3),
            "due_score": round(d_score, 3),
            "recency_confidence": round(confidence, 3),
            "quantity_trend": record.quantity_trend,
        },
        available_stock_units=snapshot.available_stock_units if snapshot else None,
        stock_status=snapshot.stock_status if snapshot else StockStatus.UNKNOWN,
        unit_price_paise=product.billing_price.paise,
        selling_unit=product.selling_unit,
        missing_features=missing,
    )


def score_opportunity(
    *,
    product: Product,
    opportunity: Opportunity,
    preferences: RetailerPreferences,
    snapshot: InventorySnapshot | None,
    purchased_sku_ids: frozenset[str],
    purchased_categories: frozenset[str],
    kind: OpportunityType,
    config: RecommendationConfig,
    source_record: PurchaseRecord | None = None,
) -> RecommendationCandidate:
    explicit = 1.0 if product.sku_id in opportunity.target_sku_ids else (
        0.5 if opportunity.is_actionable and (
            product.brand in opportunity.target_brands
            or product.category in opportunity.target_categories
        ) else 0.0
    )
    brand_affinity = 1.0 if product.brand in preferences.preferred_brands else 0.0
    category_relevance = 1.0 if product.category in purchased_categories else 0.3
    novelty = 0.0 if product.sku_id in purchased_sku_ids else 1.0
    stock_feature = snapshot.stock_status.availability_score if snapshot else None

    score, missing = weighted_score(
        {
            "explicit_opportunity": explicit,
            "brand_affinity": brand_affinity,
            "category_relevance": category_relevance,
            "not_regularly_purchased": novelty,
            "stock_availability": stock_feature,
        },
        config.opportunity_weights,
    )

    reasons: list[ReasonCode] = []
    if explicit >= 1.0:
        reasons.append(ReasonCode.EXPLICIT_OPPORTUNITY)
    if brand_affinity:
        reasons.append(ReasonCode.BRAND_AFFINITY)
    if category_relevance >= 1.0:
        reasons.append(ReasonCode.CATEGORY_RELEVANCE)
    if novelty:
        reasons.append(ReasonCode.NOT_REGULARLY_PURCHASED)
    if kind is OpportunityType.TRADE_UP:
        reasons.append(ReasonCode.LARGER_PACK_AVAILABLE)
    if snapshot is not None:
        reasons.append(
            ReasonCode.LOW_STOCK_LIMITED if snapshot.is_constrained else ReasonCode.IN_STOCK
        )

    facts: dict[str, Any] = {
        "opportunity_note": opportunity.raw,
        "preferred_brands": list(preferences.preferred_brands),
        "already_purchased": product.sku_id in purchased_sku_ids,
    }
    if kind is OpportunityType.TRADE_UP and source_record is not None:
        facts["trade_up_from_sku"] = source_record.sku_id
        facts["trade_up_from_last_quantity"] = source_record.last_order_quantity_units
        explanation = (
            f"Already buys the smaller pack "
            f"({source_record.last_order_quantity_units} units last order); "
            f"{product.pack_size_raw} is the larger pack in the same range."
        )
    elif explicit >= 1.0:
        explanation = (
            f"Named as an opportunity for this retailer "
            f"(\"{opportunity.raw}\") and not currently in their purchase history."
        )
    else:
        explanation = (
            f"{product.brand} is among this retailer's preferred brands"
            if brand_affinity else
            f"Relevant to the {product.category} category this retailer already buys"
        ) + "; not currently in their purchase history."

    return RecommendationCandidate(
        sku_id=product.sku_id,
        product_name=product.product_name,
        pack_size=product.pack_size_raw,
        opportunity_type=kind,
        score=round(score, 4),
        reason_codes=tuple(reasons),
        explanation=explanation,
        facts=facts,
        available_stock_units=snapshot.available_stock_units if snapshot else None,
        stock_status=snapshot.stock_status if snapshot else StockStatus.UNKNOWN,
        unit_price_paise=product.billing_price.paise,
        selling_unit=product.selling_unit,
        missing_features=missing,
    )


def score_discovery(
    *,
    product: Product,
    preferences: RetailerPreferences,
    snapshot: InventorySnapshot | None,
    purchased_categories: frozenset[str],
    peer_retailers: int,
    peer_mean_monthly: float,
    total_retailers: int,
    peak_mean_monthly: float,
    config: RecommendationConfig,
) -> RecommendationCandidate:
    """A product this retailer does not buy, offered because the market does.

    The justification is market evidence, not a guess: how many of the other retailers
    in the book buy this SKU, and how much of it they move in a month. It is the same
    answer for every retailer, which is the point -- it is a statement about what is
    selling, not a claim about this outlet's shelf.

    Scored below an explicit opportunity on purpose. When the workbook names a specific
    opportunity for someone, that is better evidence than general popularity and should
    win the slot.
    """
    adoption = (peer_retailers / total_retailers) if total_retailers else 0.0
    demand = (peer_mean_monthly / peak_mean_monthly) if peak_mean_monthly else 0.0
    category_relevance = 1.0 if product.category in purchased_categories else 0.3
    brand_affinity = 1.0 if product.brand in preferences.preferred_brands else 0.0

    score, missing = weighted_score(
        {
            "peer_adoption": adoption,
            "peer_demand": min(demand, 1.0),
            "category_relevance": category_relevance,
            "brand_affinity": brand_affinity,
        },
        config.discovery_weights,
    )

    reasons = [ReasonCode.NOT_REGULARLY_PURCHASED, ReasonCode.POPULAR_WITH_PEERS]
    if brand_affinity:
        reasons.append(ReasonCode.BRAND_AFFINITY)
    if category_relevance >= 1.0:
        reasons.append(ReasonCode.CATEGORY_RELEVANCE)
    if snapshot is not None:
        reasons.append(
            ReasonCode.LOW_STOCK_LIMITED if snapshot.is_constrained else ReasonCode.IN_STOCK
        )

    return RecommendationCandidate(
        sku_id=product.sku_id,
        product_name=product.product_name,
        pack_size=product.pack_size_raw,
        opportunity_type=OpportunityType.CROSS_SELL,
        score=round(score, 4),
        reason_codes=tuple(reasons),
        explanation=(
            f"{peer_retailers} of {total_retailers} retailers stock this and move "
            f"about {peer_mean_monthly:.0f} units a month; not in this retailer's "
            f"purchase history."
        ),
        facts={
            "peer_retailers": peer_retailers,
            "total_retailers": total_retailers,
            "peer_mean_monthly_units": round(peer_mean_monthly, 1),
            "already_purchased": False,
            "discovery": True,
        },
        available_stock_units=snapshot.available_stock_units if snapshot else None,
        stock_status=snapshot.stock_status if snapshot else StockStatus.UNKNOWN,
        unit_price_paise=product.billing_price.paise,
        selling_unit=product.selling_unit,
        missing_features=missing,
    )


def select_final(
    candidates: Sequence[RecommendationCandidate], config: RecommendationConfig
) -> list[RecommendationCandidate]:
    """Apply the hard filters and the per-kind caps, then rank.

    Order matters: the stock filter runs before the caps, so an out-of-stock item
    cannot consume the single cross-sell slot and leave the call with nothing to offer.
    """
    min_score = float(config.limits["min_score_to_offer"])
    orderable = [c for c in candidates if c.is_orderable and c.score >= min_score]

    ranked = sorted(orderable, key=lambda c: (-c.score, c.sku_id))
    caps = {
        OpportunityType.CROSS_SELL: int(config.limits["max_cross_sell"]),
        OpportunityType.TRADE_UP: int(config.limits["max_trade_up"]),
    }
    used: dict[OpportunityType, int] = {}
    chosen: list[RecommendationCandidate] = []
    seen_skus: set[str] = set()

    for candidate in ranked:
        if candidate.sku_id in seen_skus:
            continue  # never offer the same SKU twice under two labels
        cap = caps.get(candidate.opportunity_type)
        if cap is not None and used.get(candidate.opportunity_type, 0) >= cap:
            continue
        chosen.append(candidate)
        seen_skus.add(candidate.sku_id)
        used[candidate.opportunity_type] = used.get(candidate.opportunity_type, 0) + 1
        if len(chosen) >= int(config.limits["max_recommendations"]):
            break

    if config.limits.get("reserve_slot_for_something_new"):
        chosen = _keep_a_slot_for_something_new(chosen, ranked, config)
    return chosen


def _keep_a_slot_for_something_new(
    chosen: list[RecommendationCandidate],
    ranked: Sequence[RecommendationCandidate],
    config: RecommendationConfig,
) -> list[RecommendationCandidate]:
    """Make room for one product the retailer does not already buy.

    Replenishment scores dominate -- a retailer with overdue items (and half the book
    is overdue) fills every slot with things they already stock. A slate like that can
    only ever re-sell the existing basket, so the lowest-scoring replenishment gives up
    its place to the best new product. One slot, not two: the usual order is still the
    bulk of the call, and this is the part that grows it.
    """
    if any(c.opportunity_type is not OpportunityType.REPLENISHMENT for c in chosen):
        return chosen
    taken = {c.sku_id for c in chosen}
    newcomer = next(
        (
            c for c in ranked
            if c.sku_id not in taken
            and c.opportunity_type is not OpportunityType.REPLENISHMENT
        ),
        None,
    )
    if newcomer is None:
        return chosen
    return [*chosen[:-1], newcomer] if chosen else [newcomer]
