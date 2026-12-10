"""Parsing Retailer_Preferences.Cross_Sell_Opportunity.

All five values that actually occur in the workbook are covered, because the column's
name misleads: only two of the five are cross-sell.
"""

from __future__ import annotations

from app.domain.entities.product import Product
from app.domain.enums import OpportunityType
from app.domain.rules.opportunity_parser import parse_opportunity


class TestTheFiveRealValues:
    def test_no_clear_opportunity_invents_nothing(self, catalogue: list[Product]) -> None:
        """23 of the 100 retailers. Silence is the correct output; a cross-sell
        conjured from "no clear opportunity" is a pitch with no basis."""
        opportunity = parse_opportunity("No clear opportunity", catalogue)
        assert opportunity.kind is OpportunityType.NONE
        assert not opportunity.is_actionable
        assert opportunity.target_sku_ids == ()

    def test_saffola_gold_replenishment_is_not_a_cross_sell(
        self, catalogue: list[Product]
    ) -> None:
        """22 retailers. This is the trap in the dataset: a replenishment cue sitting in
        a column named cross-sell. Pitching a product the retailer already buys as if it
        were new is exactly what makes an agent sound scripted."""
        opportunity = parse_opportunity("Saffola Gold replenishment", catalogue)
        assert opportunity.kind is OpportunityType.REPLENISHMENT
        assert set(opportunity.target_sku_ids) == {"P006", "P007"}

    def test_parachute_trade_up_resolves_both_ends(self, catalogue: list[Product]) -> None:
        """23 retailers. "Parachute 200 ml" alone matches three SKUs (P002 Coconut Oil,
        P004 Advansed Jasmine, P005 Advansed Aloe Vera). Resolving the 500 ml target
        first identifies the family as Parachute Coconut Oil, which makes the source
        P002 unambiguous."""
        opportunity = parse_opportunity("Parachute 200 ml to 500 ml trade-up", catalogue)
        assert opportunity.kind is OpportunityType.TRADE_UP
        assert opportunity.target_sku_ids == ("P001",)
        assert opportunity.from_sku_ids == ("P002",)
        assert "P004" not in opportunity.from_sku_ids
        assert "P005" not in opportunity.from_sku_ids

    def test_personal_care_cross_sell_spans_two_brands(
        self, catalogue: list[Product]
    ) -> None:
        """19 retailers."""
        opportunity = parse_opportunity(
            "Livon / Set Wet personal care cross-sell", catalogue
        )
        assert opportunity.kind is OpportunityType.CROSS_SELL
        assert set(opportunity.target_brands) == {"Livon", "Set Wet"}
        assert set(opportunity.target_sku_ids) == {"P012", "P013", "P014", "P015"}
        assert opportunity.target_categories == ("Personal care",)

    def test_oats_cross_sell(self, catalogue: list[Product]) -> None:
        """13 retailers."""
        opportunity = parse_opportunity("Saffola Oats cross-sell", catalogue)
        assert opportunity.kind is OpportunityType.CROSS_SELL
        assert set(opportunity.target_sku_ids) == {"P009", "P010"}
        assert opportunity.target_categories == ("Foods",)


class TestUnknownText:
    def test_unrecognised_note_yields_no_opportunity(
        self, catalogue: list[Product]
    ) -> None:
        """Imported fields are untrusted data. Text we cannot read becomes silence, not
        an improvised pitch."""
        for raw in ["", "   ", None, "promo blast all skus", "ask about the weather"]:
            assert parse_opportunity(raw, catalogue).kind is OpportunityType.NONE

    def test_parses_without_a_catalogue(self) -> None:
        """Classification does not depend on SKU resolution succeeding."""
        opportunity = parse_opportunity("Saffola Oats cross-sell", ())
        assert opportunity.kind is OpportunityType.CROSS_SELL
        assert opportunity.target_sku_ids == ()
        assert opportunity.target_brands == ("Saffola Oats",)

    def test_is_robust_to_spacing_and_case(self, catalogue: list[Product]) -> None:
        for raw in [
            "saffola gold REPLENISHMENT",
            "  Saffola   Gold   replenishment  ",
            "Saffola Gold reorder",
        ]:
            assert parse_opportunity(raw, catalogue).kind is OpportunityType.REPLENISHMENT
