"""Pack and unit conversion.

Covers Call_Scenarios CS07 (boxes versus pieces), CS12 (pack ambiguity) and the
"10 litres of Saffola Gold" case the foundation pack works through in doc 11.
"""

from __future__ import annotations

import pytest

from app.domain.entities.product import Product
from app.domain.rules.unit_resolver import (
    ConversionRule,
    UnitResolution,
    resolve_units,
)


@pytest.fixture
def gold(by_sku: dict[str, Product]) -> list[Product]:
    return [by_sku["P006"], by_sku["P007"]]          # 1 litre, 5 litre


@pytest.fixture
def parachute(by_sku: dict[str, Product]) -> list[Product]:
    return [by_sku["P001"], by_sku["P002"], by_sku["P003"]]   # 500 ml, 200 ml, 1 litre


@pytest.fixture
def oats(by_sku: dict[str, Product]) -> list[Product]:
    return [by_sku["P009"], by_sku["P010"]]          # 500 g, 1 kg


class TestWorkbookRule:
    def test_ten_litres_of_saffola_gold_is_ten_one_litre_packs(
        self, gold: list[Product]
    ) -> None:
        """The workbook README states it outright: "Saffola Gold is represented as
        1-litre packs; 10 litres = 10 units"."""
        result = resolve_units(count=10, unit_token="litre", candidates=gold)
        assert result.is_resolved
        assert result.sku_id == "P006"
        assert result.units == 10

    def test_the_five_litre_alternative_is_still_reported(
        self, gold: list[Product]
    ) -> None:
        """Resolving is not the same as hiding the other reading. The agent can mention
        that two 5-litre jars would also do."""
        result = resolve_units(count=10, unit_token="litre", candidates=gold)
        assert [a.sku_id for a in result.alternatives] == ["P007"]
        assert "2 x 5 litre" in (result.note or "")


class TestExactPackMatch:
    def test_five_litres_means_the_five_litre_jar(self, gold: list[Product]) -> None:
        """A retailer asking for "paanch litre Saffola Gold" wants the 5-litre jar, not
        five 1-litre bottles. The stated amount being exactly one pack is the dominant
        reading in retail speech."""
        result = resolve_units(count=5, unit_token="litre", candidates=gold)
        assert result.rule is ConversionRule.MEASURED_EXACT_PACK_MATCH
        assert (result.sku_id, result.units) == ("P007", 1)

    @pytest.mark.parametrize(
        ("count", "unit", "sku"),
        [(500, "ml", "P001"), (200, "ml", "P002"), (1, "litre", "P003")],
    )
    def test_pack_sized_requests_select_that_pack(
        self, parachute: list[Product], count: int, unit: str, sku: str
    ) -> None:
        result = resolve_units(count=count, unit_token=unit, candidates=parachute)
        assert result.is_resolved
        assert (result.sku_id, result.units) == (sku, 1)

    def test_one_kg_of_oats_is_the_one_kg_pack(self, oats: list[Product]) -> None:
        result = resolve_units(count=1, unit_token="kg", candidates=oats)
        assert (result.sku_id, result.units) == ("P010", 1)


class TestUnitPreference:
    def test_kg_selects_the_kilo_pack_over_four_half_kilos(
        self, oats: list[Product]
    ) -> None:
        result = resolve_units(count=2, unit_token="kg", candidates=oats)
        assert (result.sku_id, result.units) == ("P010", 2)

    def test_litres_selects_the_litre_pack(self, parachute: list[Product]) -> None:
        result = resolve_units(count=3, unit_token="litre", candidates=parachute)
        assert (result.sku_id, result.units) == ("P003", 3)


class TestUndefinedBulkUnits:
    @pytest.mark.parametrize("unit", ["box", "boxes", "carton", "case", "peti", "outer"])
    def test_bulk_units_are_refused_not_guessed(
        self, by_sku: dict[str, Product], unit: str
    ) -> None:
        """Call_Scenarios CS07. Product_Master carries no box configuration, so there is
        no honest conversion. Assuming a case of 12 or 24 would move the order value by
        hundreds of rupees on a single line."""
        result = resolve_units(count=2, unit_token=unit, candidates=[by_sku["P001"]])
        assert result.outcome is UnitResolution.CLARIFY
        assert result.rule is ConversionRule.UNDEFINED_BULK_UNIT
        assert result.units is None
        assert unit in (result.question or "")


class TestPackAmbiguity:
    def test_bare_count_against_several_packs_asks_which(
        self, parachute: list[Product]
    ) -> None:
        """Call_Scenarios CS12: "Parachute small bottle" matches several SKUs."""
        result = resolve_units(count=15, unit_token=None, candidates=parachute)
        assert result.outcome is UnitResolution.CLARIFY
        assert {a.sku_id for a in result.alternatives} == {"P001", "P002", "P003"}

    def test_pieces_against_two_pack_sizes_asks_which(self, gold: list[Product]) -> None:
        result = resolve_units(count=10, unit_token="pieces", candidates=gold)
        assert result.outcome is UnitResolution.CLARIFY

    def test_equally_valid_divisions_ask_rather_than_pick(
        self, oats: list[Product]
    ) -> None:
        """2000 g is four 500 g packs or two 1 kg packs, and nothing in the request
        favours either."""
        result = resolve_units(count=2000, unit_token="g", candidates=oats)
        assert result.outcome is UnitResolution.CLARIFY
        assert result.rule is ConversionRule.MULTIPLE_PACKS_MATCH


class TestRefusals:
    def test_non_exact_division_asks_rather_than_rounds(
        self, by_sku: dict[str, Product]
    ) -> None:
        result = resolve_units(count=7, unit_token="litre", candidates=[by_sku["P007"]])
        assert result.outcome is UnitResolution.CLARIFY
        assert result.rule is ConversionRule.NON_EXACT_DIVISION

    def test_wrong_dimension_is_rejected(self, oats: list[Product]) -> None:
        """Oats are sold by mass. Asking for litres of them is a mishearing."""
        result = resolve_units(count=3, unit_token="litre", candidates=oats)
        assert result.outcome is UnitResolution.CLARIFY
        assert result.rule is ConversionRule.DIMENSION_MISMATCH

    def test_no_candidates_asks_which_product(self) -> None:
        result = resolve_units(count=5, unit_token="pieces", candidates=[])
        assert result.outcome is UnitResolution.CLARIFY

    @pytest.mark.parametrize("count", [0, -5])
    def test_non_positive_count_never_resolves(
        self, by_sku: dict[str, Product], count: int
    ) -> None:
        result = resolve_units(count=count, unit_token="pieces", candidates=[by_sku["P001"]])
        assert result.outcome is UnitResolution.CLARIFY


class TestDirectUnits:
    def test_pieces_of_a_single_sku(self, by_sku: dict[str, Product]) -> None:
        result = resolve_units(count=15, unit_token="pieces", candidates=[by_sku["P001"]])
        assert (result.sku_id, result.units) == ("P001", 15)

    def test_sachets(self, by_sku: dict[str, Product]) -> None:
        result = resolve_units(count=24, unit_token="sachets", candidates=[by_sku["P011"]])
        assert (result.sku_id, result.units) == ("P011", 24)

    def test_every_resolution_explains_its_arithmetic(
        self, by_sku: dict[str, Product]
    ) -> None:
        """The note reaches the read-back and the audit trail, so the retailer and a
        reviewer can both see how a spoken amount became a unit count."""
        result = resolve_units(count=10, unit_token="litre",
                               candidates=[by_sku["P006"], by_sku["P007"]])
        assert result.note
