"""Parse ``Retailer_Preferences.Cross_Sell_Opportunity`` into a typed opportunity.

The column holds exactly five distinct values across the 100 retailers:

    "No clear opportunity"                          23 retailers
    "Parachute 200 ml to 500 ml trade-up"           23
    "Saffola Gold replenishment"                    22
    "Livon / Set Wet personal care cross-sell"      19
    "Saffola Oats cross-sell"                       13

Two things make this worth a real parser rather than a lookup table.

First, the column is *named* cross-sell but only two of its five values are cross-sell.
"Saffola Gold replenishment" is a replenishment cue for a product the retailer already
buys; pitching it as a new product would be obviously wrong to the retailer and would
read as a scripted bot. "Parachute 200 ml to 500 ml trade-up" is a pack upgrade. The
foundation pack calls this out explicitly and it is the single easiest way to get the
recommendation logic wrong.

Second, SKU targets are resolved against the actual catalogue rather than hardcoded, so
the rule survives a catalogue change. Pack trade-ups resolve the *target* pack first and
then constrain the source to the same product family -- necessary here because
"Parachute 200 ml" alone matches three SKUs (P002 Coconut Oil, P004 Advansed Jasmine,
P005 Advansed Aloe Vera) while "Parachute 500 ml" matches only P001, which identifies
the family as Parachute Coconut Oil and makes the source P002 unambiguous.

Anything that does not match a known shape yields ``NONE``. An unrecognised note is
never turned into an invented pitch.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from app.domain.entities.product import Product
from app.domain.entities.retailer import Opportunity
from app.domain.enums import OpportunityType

_NO_OPPORTUNITY = re.compile(r"^\s*(no\s+clear\s+opportunity|none|n/?a|-)?\s*$", re.I)

# "<family> <from-pack> to <to-pack> trade-up"
_TRADE_UP = re.compile(
    r"^\s*(?P<family>.+?)\s+(?P<from_pack>\d+(?:\.\d+)?\s*[a-z]+)\s+to\s+"
    r"(?P<to_pack>\d+(?:\.\d+)?\s*[a-z]+)\s+(?:trade[-\s]?up|upgrade)\s*$",
    re.I,
)

# "<subject> replenishment"
_REPLENISHMENT = re.compile(r"^\s*(?P<subject>.+?)\s+(?:replenishment|reorder|repeat)\s*$", re.I)

# "<subject> [<category>] cross-sell"   -- subject may be "A / B"
_CROSS_SELL = re.compile(r"^\s*(?P<subject>.+?)\s+(?:cross[-\s]?sell|cross[-\s]?selling)\s*$", re.I)

_KNOWN_CATEGORY_WORDS = {
    "personal care": "Personal care",
    "coconut oil": "Coconut oil",
    "edible oil": "Edible oil",
    "foods": "Foods",
    "food": "Foods",
}


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def _norm_pack(text: str) -> str:
    """Normalise "500ml" / "500 ML" / "1litre" to a comparable form."""
    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*([a-z]+)\s*$", text.strip(), re.I)
    if not m:
        return _norm(text)
    return f"{m.group(1)} {m.group(2).lower()}"


def _packs_equal(catalogue_pack: str, wanted: str) -> bool:
    from app.domain.value_objects.pack_size import PackSize

    a, b = PackSize.parse(catalogue_pack), PackSize.parse(wanted)
    if a.is_measurable and b.is_measurable:
        return a.base_quantity == b.base_quantity
    return _norm_pack(catalogue_pack) == _norm_pack(wanted)


def _split_subjects(subject: str) -> list[str]:
    return [s.strip() for s in re.split(r"\s*(?:/|,|\band\b|\+|&)\s*", subject) if s.strip()]


def _extract_category(subject: str) -> tuple[str, str | None]:
    """Strip a trailing category phrase, e.g. "Livon / Set Wet personal care"."""
    low = _norm(subject)
    for phrase, canonical in sorted(_KNOWN_CATEGORY_WORDS.items(), key=lambda kv: -len(kv[0])):
        if low.endswith(phrase):
            return subject[: len(subject) - len(phrase)].strip(" /,-"), canonical
    return subject, None


def _match_products(
    catalogue: Sequence[Product], subject: str, *, pack: str | None = None
) -> list[Product]:
    """Products whose name or brand contains ``subject`` (and match ``pack`` if given)."""
    needle = _norm(subject)
    if not needle:
        return []
    hits = [
        p for p in catalogue
        if needle in _norm(p.product_name) or needle == _norm(p.brand)
    ]
    if pack is not None:
        hits = [p for p in hits if _packs_equal(p.pack_size_raw, pack)]
    return hits


def parse_opportunity(raw: str | None, catalogue: Sequence[Product] = ()) -> Opportunity:
    text = (raw or "").strip()
    if _NO_OPPORTUNITY.match(text):
        return Opportunity(kind=OpportunityType.NONE, raw=text)

    # --- pack trade-up ----------------------------------------------------
    if m := _TRADE_UP.match(text):
        family, from_pack, to_pack = m.group("family"), m.group("from_pack"), m.group("to_pack")
        targets = _match_products(catalogue, family, pack=to_pack)
        sources: list[Product] = []
        if len(targets) == 1:
            # Target pack identifies the product family; constrain the source to it so
            # "Parachute 200 ml" cannot drag in the Advansed variants.
            sources = _match_products(catalogue, targets[0].product_name, pack=from_pack)
        if not sources:
            sources = _match_products(catalogue, family, pack=from_pack)
        return Opportunity(
            kind=OpportunityType.TRADE_UP,
            raw=text,
            target_sku_ids=tuple(p.sku_id for p in targets),
            from_sku_ids=tuple(p.sku_id for p in sources),
            target_brands=tuple({p.brand for p in targets}) or (family,),
        )

    # --- replenishment ----------------------------------------------------
    if m := _REPLENISHMENT.match(text):
        subject, category = _extract_category(m.group("subject"))
        targets = _match_products(catalogue, subject)
        return Opportunity(
            kind=OpportunityType.REPLENISHMENT,
            raw=text,
            target_sku_ids=tuple(p.sku_id for p in targets),
            target_brands=tuple({p.brand for p in targets}) or (subject,),
            target_categories=(category,) if category else (),
        )

    # --- cross-sell -------------------------------------------------------
    if m := _CROSS_SELL.match(text):
        subject, category = _extract_category(m.group("subject"))
        targets: list[Product] = []
        brands: list[str] = []
        for part in _split_subjects(subject):
            hits = _match_products(catalogue, part)
            if hits:
                targets.extend(hits)
                brands.extend({p.brand for p in hits})
            else:
                brands.append(part)
        categories = {category} if category else {p.category for p in targets}
        return Opportunity(
            kind=OpportunityType.CROSS_SELL,
            raw=text,
            target_sku_ids=tuple(dict.fromkeys(p.sku_id for p in targets)),
            target_brands=tuple(dict.fromkeys(brands)),
            target_categories=tuple(sorted(c for c in categories if c)),
        )

    # Unknown shape: no opportunity. Never invent a pitch from text we cannot read.
    return Opportunity(kind=OpportunityType.NONE, raw=text)
