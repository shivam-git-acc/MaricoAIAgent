from __future__ import annotations

from enum import StrEnum


class OpportunityType(StrEnum):
    """Recommendation candidate kinds.

    These are kept strictly distinct because the workbook's Cross_Sell_Opportunity
    column mislabels one of them: "Saffola Gold replenishment" is a REPLENISHMENT
    opportunity sitting in a column named cross-sell. Treating it as CROSS_SELL would
    make the agent pitch a product the retailer already buys as if it were new.
    """

    REPLENISHMENT = "REPLENISHMENT"
    CROSS_SELL = "CROSS_SELL"
    TRADE_UP = "TRADE_UP"
    NONE = "NONE"


class ReasonCode(StrEnum):
    """Machine-readable justification attached to every recommendation.

    Every candidate the agent offers must carry at least one of these, so that any
    suggestion can be traced back to a data fact rather than model invention.
    """

    REORDER_DUE = "REORDER_DUE"
    REORDER_OVERDUE = "REORDER_OVERDUE"
    REORDER_APPROACHING = "REORDER_APPROACHING"
    PURCHASE_HISTORY = "PURCHASE_HISTORY"
    HIGH_HISTORICAL_DEMAND = "HIGH_HISTORICAL_DEMAND"
    EXPLICIT_OPPORTUNITY = "EXPLICIT_OPPORTUNITY"
    BRAND_AFFINITY = "BRAND_AFFINITY"
    CATEGORY_RELEVANCE = "CATEGORY_RELEVANCE"
    NOT_REGULARLY_PURCHASED = "NOT_REGULARLY_PURCHASED"
    POPULAR_WITH_PEERS = "POPULAR_WITH_PEERS"
    LARGER_PACK_AVAILABLE = "LARGER_PACK_AVAILABLE"
    IN_STOCK = "IN_STOCK"
    LOW_STOCK_LIMITED = "LOW_STOCK_LIMITED"
