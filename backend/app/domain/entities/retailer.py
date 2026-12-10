"""Retailer, preferences and the derived call-eligibility decision."""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field

from app.domain.enums import Language, OpportunityType


@dataclass(frozen=True, slots=True)
class Retailer:
    """A row of Retailer_Master."""

    retailer_id: str
    name: str
    city: str
    state: str
    preferred_language: Language
    outlet_type: str
    segment: str
    distributor_id: str
    synthetic_contact_id: str
    estimated_monthly_sales_inr: int

    @property
    def honorific_name(self) -> str:
        """Surname + ji where a surname is recognisable, else the full outlet name.

        The challenge's illustrative call opens "Namaste Sharma ji" for Sharma Traders.
        Outlet names like "Modern Kirana Store" have no personal surname, so the full
        name is used rather than inventing one.
        """
        tokens = self.name.split()
        generic = {
            "traders", "kirana", "store", "stores", "provision", "provisions", "general",
            "mart", "mini-mart", "minimart", "supermarket", "super", "agency", "agencies",
            "enterprises", "trading", "company", "shop", "daily", "needs", "bazaar",
            "emporium", "and", "&", "co", "sons", "brothers", "modern", "new", "the",
        }
        for token in tokens:
            if token.lower().strip(".,") not in generic and token[0].isupper():
                return f"{token} ji"
        return self.name


@dataclass(frozen=True, slots=True)
class CallingWindow:
    """Preferred_Calling_Window, e.g. "17:00-19:00" (40 of 100 retailers)."""

    start: dt.time
    end: dt.time
    raw: str

    @classmethod
    def parse(cls, raw: str | None) -> CallingWindow | None:
        if not raw:
            return None
        m = re.match(r"^\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*$", raw)
        if not m:
            return None
        sh, sm, eh, em = (int(g) for g in m.groups())
        try:
            return cls(dt.time(sh, sm), dt.time(eh, em), raw.strip())
        except ValueError:
            return None

    def contains(self, moment: dt.time) -> bool:
        if self.start <= self.end:
            return self.start <= moment <= self.end
        return moment >= self.start or moment <= self.end  # wraps midnight

    def __str__(self) -> str:
        return self.raw


@dataclass(frozen=True, slots=True)
class Opportunity:
    """A parsed Cross_Sell_Opportunity.

    The column name is misleading: of its five distinct values one is a replenishment
    cue and one a pack trade-up. ``kind`` records what it actually is.
    """

    kind: OpportunityType
    raw: str
    target_sku_ids: tuple[str, ...] = ()
    from_sku_ids: tuple[str, ...] = ()
    target_brands: tuple[str, ...] = ()
    target_categories: tuple[str, ...] = ()

    @property
    def is_actionable(self) -> bool:
        return self.kind is not OpportunityType.NONE


@dataclass(frozen=True, slots=True)
class RetailerPreferences:
    """A row of Retailer_Preferences."""

    retailer_id: str
    preferred_calling_window: CallingWindow | None
    preferred_language: Language
    preferred_brands: tuple[str, ...]
    purchase_frequency_days: int
    typical_order_value_inr: int
    opportunity: Opportunity
    do_not_call: bool

    @property
    def effective_frequency_days(self) -> int:
        """Guards the due-ratio divide. Dataset range is 4-33 days."""
        return max(self.purchase_frequency_days, 1)


@dataclass(frozen=True, slots=True)
class CallEligibility:
    """Whether the outbound calling workflow may contact this retailer, and why."""

    retailer_id: str
    callable: bool
    blocking_reason: str | None = None
    warnings: tuple[str, ...] = field(default_factory=tuple)
    within_calling_window: bool | None = None

    @classmethod
    def blocked_dnc(cls, retailer_id: str) -> CallEligibility:
        return cls(
            retailer_id=retailer_id,
            callable=False,
            blocking_reason=(
                "Do_Not_Call_Flag is set for this retailer. The outbound calling "
                "workflow must not contact them."
            ),
        )
