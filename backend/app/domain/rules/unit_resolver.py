"""Convert a retailer's stated quantity into canonical selling units.

This is where "10 litres of Saffola Gold" becomes an order line, and where "2 boxes"
refuses to become one.

Three outcomes, never a fourth:

    RESOLVED     a unit count, with the rule that produced it recorded so the read-back
                 and the audit trail can both explain the arithmetic.
    CLARIFY      the request is real but underdetermined. Produces the question to ask.
    REFUSED      the unit has no configuration anywhere in the dataset.

The conversion rules, in priority order:

1. **Direct** -- the retailer's unit is the product's own selling unit (or a synonym),
   or no unit was stated. "15 pieces" of a piece-sold SKU is 15 units.

2. **Undefined bulk** -- box, carton, case, peti, outer. ``Product_Master`` carries no
   box configuration, so there is no honest conversion. Always CLARIFY. This is
   Call_Scenarios CS07, and the reason it matters is that guessing a case size of 12 or
   24 changes the order value by hundreds of rupees.

3. **Measured** -- the retailer spoke in ml / litre / g / kg. The pack size is parsed
   into a base quantity and divided. Non-exact division clarifies rather than rounds: a
   retailer asking for 7 litres of a 5-litre pack gets a question, not 1.4 packs.

   Where several packs of the same product divide exactly -- 10 litres is both ten
   1-litre packs and two 5-litre packs -- the pack whose own size equals one of the
   retailer's stated units wins. Saying "litres" selects the 1-litre pack, so
   10 litres = 10 units, which is exactly the arithmetic the workbook README
   prescribes ("Saffola Gold is represented as 1-litre packs; 10 litres = 10 units").
   Saying "kg" of Saffola Oats selects the 1 kg pack over four 500 g packs by the same
   rule. The alternatives are still returned, so the agent can mention them.

4. **Dimension mismatch** -- a mass unit against a volume pack, or a measured unit
   against a pack size that does not parse. CLARIFY.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum

from app.domain.entities.product import Product
from app.domain.value_objects.pack_size import (
    SELLING_UNIT_SYNONYMS,
    UNDEFINED_BULK_UNITS,
    Dimension,
    PackSize,
)

_MEASUREMENT_FACTORS: dict[str, tuple[Dimension, Decimal]] = {
    "ml": (Dimension.VOLUME, Decimal(1)),
    "millilitre": (Dimension.VOLUME, Decimal(1)),
    "milliliter": (Dimension.VOLUME, Decimal(1)),
    "l": (Dimension.VOLUME, Decimal(1000)),
    "lt": (Dimension.VOLUME, Decimal(1000)),
    "ltr": (Dimension.VOLUME, Decimal(1000)),
    "litre": (Dimension.VOLUME, Decimal(1000)),
    "litres": (Dimension.VOLUME, Decimal(1000)),
    "liter": (Dimension.VOLUME, Decimal(1000)),
    "liters": (Dimension.VOLUME, Decimal(1000)),
    "g": (Dimension.MASS, Decimal(1)),
    "gm": (Dimension.MASS, Decimal(1)),
    "gms": (Dimension.MASS, Decimal(1)),
    "gram": (Dimension.MASS, Decimal(1)),
    "grams": (Dimension.MASS, Decimal(1)),
    "kg": (Dimension.MASS, Decimal(1000)),
    "kilo": (Dimension.MASS, Decimal(1000)),
    "kilos": (Dimension.MASS, Decimal(1000)),
    "kilogram": (Dimension.MASS, Decimal(1000)),
}


class UnitResolution(StrEnum):
    RESOLVED = "RESOLVED"
    CLARIFY = "CLARIFY"
    REFUSED = "REFUSED"


class ConversionRule(StrEnum):
    DIRECT_SELLING_UNIT = "DIRECT_SELLING_UNIT"
    NO_UNIT_STATED = "NO_UNIT_STATED"
    MEASURED_TO_PACK = "MEASURED_TO_PACK"
    MEASURED_EXACT_PACK_MATCH = "MEASURED_EXACT_PACK_MATCH"
    MEASURED_TO_PACK_UNIT_PREFERENCE = "MEASURED_TO_PACK_UNIT_PREFERENCE"
    UNDEFINED_BULK_UNIT = "UNDEFINED_BULK_UNIT"
    NON_EXACT_DIVISION = "NON_EXACT_DIVISION"
    DIMENSION_MISMATCH = "DIMENSION_MISMATCH"
    MULTIPLE_PACKS_MATCH = "MULTIPLE_PACKS_MATCH"
    NO_CANDIDATE = "NO_CANDIDATE"


@dataclass(frozen=True, slots=True)
class PackOption:
    sku_id: str
    display_name: str
    units: int
    pack_size: str

    def describe(self) -> str:
        return f"{self.units} x {self.pack_size} ({self.display_name})"


@dataclass(frozen=True, slots=True)
class UnitResolutionResult:
    outcome: UnitResolution
    rule: ConversionRule
    sku_id: str | None = None
    units: int | None = None
    note: str | None = None
    question: str | None = None
    alternatives: tuple[PackOption, ...] = field(default_factory=tuple)

    @property
    def is_resolved(self) -> bool:
        return self.outcome is UnitResolution.RESOLVED and self.units is not None


def _synonyms_for(selling_unit: str) -> set[str]:
    base = {selling_unit.strip().lower()}
    base.update(s.strip().lower() for s in SELLING_UNIT_SYNONYMS.get(selling_unit, ()))
    return base


def resolve_units(
    *,
    count: int,
    unit_token: str | None,
    candidates: Sequence[Product],
) -> UnitResolutionResult:
    """Turn ``count`` of ``unit_token`` into a unit count for one of ``candidates``."""
    if count <= 0:
        return UnitResolutionResult(
            outcome=UnitResolution.CLARIFY, rule=ConversionRule.NO_CANDIDATE,
            question="How many units would you like?",
        )
    if not candidates:
        return UnitResolutionResult(
            outcome=UnitResolution.CLARIFY, rule=ConversionRule.NO_CANDIDATE,
            question="Which product did you mean?",
        )

    token = (unit_token or "").strip().lower()

    # --- 2. undefined bulk units ------------------------------------------
    if token in UNDEFINED_BULK_UNITS:
        example = candidates[0]
        return UnitResolutionResult(
            outcome=UnitResolution.CLARIFY,
            rule=ConversionRule.UNDEFINED_BULK_UNIT,
            question=(
                f"I do not have a {token} configuration for "
                f"{example.product_name}. How many individual "
                f"{example.unit_label(2)} would that be?"
            ),
            note=(
                f"'{token}' has no pack configuration in Product_Master; "
                f"conversion refused rather than assumed"
            ),
        )

    # --- 1. direct / no unit ----------------------------------------------
    if not token:
        if len(candidates) == 1:
            product = candidates[0]
            return UnitResolutionResult(
                outcome=UnitResolution.RESOLVED, rule=ConversionRule.NO_UNIT_STATED,
                sku_id=product.sku_id, units=count,
                note=f"{count} {product.unit_label(count)} (product's selling unit)",
            )
        return _ask_which_pack(candidates, count)

    direct = [p for p in candidates if token in _synonyms_for(p.selling_unit)]
    if len(direct) == 1:
        product = direct[0]
        return UnitResolutionResult(
            outcome=UnitResolution.RESOLVED, rule=ConversionRule.DIRECT_SELLING_UNIT,
            sku_id=product.sku_id, units=count,
            note=f"{count} {product.unit_label(count)} stated directly",
        )

    # --- 3. measured units -------------------------------------------------
    measurement = _MEASUREMENT_FACTORS.get(token)
    if measurement is not None:
        dimension, factor = measurement
        base_qty = Decimal(count) * factor
        options: list[PackOption] = []
        non_exact: list[Product] = []
        mismatched = 0
        for product in candidates:
            pack: PackSize = product.pack
            if not pack.is_measurable or pack.dimension is not dimension:
                mismatched += 1
                continue
            packs = pack.packs_for_base_quantity(base_qty)
            if packs is None or packs <= 0:
                non_exact.append(product)
                continue
            options.append(PackOption(
                sku_id=product.sku_id, display_name=product.display_name,
                units=packs, pack_size=product.pack_size_raw,
            ))

        # 3a. The stated amount is exactly one pack. "paanch litre Saffola Gold"
        #     means the 5-litre jar, not five 1-litre bottles -- and "ek litre
        #     Parachute" means the 1-litre bottle. This reading dominates in retail
        #     speech, so it takes priority over the per-unit preference below. The
        #     alternatives are recorded and the read-back names the pack explicitly,
        #     so the retailer still hears and can correct the interpretation.
        exact_pack = [o for o in options if o.units == 1]
        if len(exact_pack) == 1 and len(options) > 1:
            best = exact_pack[0]
            others = tuple(o for o in options if o.sku_id != best.sku_id)
            return UnitResolutionResult(
                outcome=UnitResolution.RESOLVED,
                rule=ConversionRule.MEASURED_EXACT_PACK_MATCH,
                sku_id=best.sku_id, units=1,
                note=(
                    f"{count} {token} -> 1 x {best.pack_size}; that pack is exactly "
                    f"{count} {token}. Alternative: "
                    f"{', '.join(o.describe() for o in others)}"
                ),
                alternatives=others,
            )

        if len(options) == 1:
            only = options[0]
            return UnitResolutionResult(
                outcome=UnitResolution.RESOLVED, rule=ConversionRule.MEASURED_TO_PACK,
                sku_id=only.sku_id, units=only.units,
                note=f"{count} {token} -> {only.units} x {only.pack_size}",
            )

        if len(options) > 1:
            # Several packs divide exactly. Prefer the pack whose own size equals one
            # of the retailer's stated units: "litres" picks the 1-litre pack.
            preferred = [
                o for o in options
                if _pack_equals_one_unit(o, candidates, factor, dimension)
            ]
            if len(preferred) == 1:
                best = preferred[0]
                others = tuple(o for o in options if o.sku_id != best.sku_id)
                return UnitResolutionResult(
                    outcome=UnitResolution.RESOLVED,
                    rule=ConversionRule.MEASURED_TO_PACK_UNIT_PREFERENCE,
                    sku_id=best.sku_id, units=best.units,
                    note=(
                        f"{count} {token} -> {best.units} x {best.pack_size}; the "
                        f"{best.pack_size} pack matches the unit stated. "
                        f"Alternative: {', '.join(o.describe() for o in others)}"
                    ),
                    alternatives=others,
                )
            return UnitResolutionResult(
                outcome=UnitResolution.CLARIFY,
                rule=ConversionRule.MULTIPLE_PACKS_MATCH,
                question=(
                    f"{count} {token} could be "
                    + " or ".join(o.describe() for o in options)
                    + ". Which would you prefer?"
                ),
                alternatives=tuple(options),
            )

        if non_exact:
            sizes = ", ".join(f"{p.pack_size_raw}" for p in non_exact)
            return UnitResolutionResult(
                outcome=UnitResolution.CLARIFY, rule=ConversionRule.NON_EXACT_DIVISION,
                question=(
                    f"{count} {token} does not divide evenly into the pack sizes we "
                    f"have ({sizes}). How many packs would you like?"
                ),
            )

        if mismatched:
            return UnitResolutionResult(
                outcome=UnitResolution.CLARIFY, rule=ConversionRule.DIMENSION_MISMATCH,
                question=(
                    f"{candidates[0].product_name} is not sold by {token}. "
                    f"How many {candidates[0].unit_label(2)} would you like?"
                ),
            )

    # --- unknown unit word against several packs --------------------------
    if len(candidates) == 1:
        product = candidates[0]
        return UnitResolutionResult(
            outcome=UnitResolution.RESOLVED, rule=ConversionRule.DIRECT_SELLING_UNIT,
            sku_id=product.sku_id, units=count,
            note=(
                f"{count} {product.unit_label(count)}; unit word '{token}' treated as "
                f"the product's selling unit"
            ),
        )
    return _ask_which_pack(candidates, count)


def _pack_equals_one_unit(
    option: PackOption,
    candidates: Sequence[Product],
    factor: Decimal,
    dimension: Dimension,
) -> bool:
    """True when this pack holds exactly one of the retailer's stated units."""
    product = next((p for p in candidates if p.sku_id == option.sku_id), None)
    if product is None:
        return False
    pack = product.pack
    return (
        pack.is_measurable
        and pack.dimension is dimension
        and pack.base_quantity == factor
    )


def _ask_which_pack(candidates: Sequence[Product], count: int) -> UnitResolutionResult:
    packs = ", ".join(p.pack_size_raw for p in candidates)
    name = candidates[0].product_name
    return UnitResolutionResult(
        outcome=UnitResolution.CLARIFY, rule=ConversionRule.MULTIPLE_PACKS_MATCH,
        question=(
            f"{name} comes in {packs}. Which pack would you like the {count} of?"
        ),
        alternatives=tuple(
            PackOption(sku_id=p.sku_id, display_name=p.display_name, units=count,
                       pack_size=p.pack_size_raw)
            for p in candidates
        ),
    )
