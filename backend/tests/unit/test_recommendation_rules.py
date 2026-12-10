"""Recommendation scoring and selection."""

from __future__ import annotations

import pytest

from app.domain.entities.product import Product
from app.domain.entities.retailer import Opportunity, RetailerPreferences
from app.domain.enums import OpportunityType, ReasonCode, StockStatus
from app.domain.rules.recommendation_rules import (
    RecommendationConfig,
    due_score,
    normalised_demand,
    recency_confidence,
    score_opportunity,
    score_replenishment,
    select_final,
    weighted_score,
)
from tests.conftest import make_record, make_snapshot


class TestConfig:
    def test_weight_sets_sum_to_one(self, rec_config: RecommendationConfig) -> None:
        rec_config.validate()

    def test_invalid_weights_are_rejected(self) -> None:
        bad = RecommendationConfig(
            replenishment_weights={"due_score": 0.9},
            opportunity_weights={"brand_affinity": 1.0}, discovery_weights={},
            bands={}, limits={}, overdue_confidence_decay=1.0,
        )
        with pytest.raises(ValueError):
            bad.validate()


class TestDueScore:
    def test_rises_monotonically_then_saturates(
        self, rec_config: RecommendationConfig
    ) -> None:
        ratios = [0.0, 0.35, 0.70, 0.85, 1.00, 1.25, 1.50]
        scores = [due_score(r, rec_config.bands) for r in ratios]
        assert scores == sorted(scores)
        assert scores[-1] == pytest.approx(1.0)

    @pytest.mark.parametrize("ratio", [1.5, 2.0, 5.0, 20.0])
    def test_cannot_exceed_one(
        self, rec_config: RecommendationConfig, ratio: float
    ) -> None:
        assert due_score(ratio, rec_config.bands) == pytest.approx(1.0)

    def test_the_bands_match_the_foundation_pack(
        self, rec_config: RecommendationConfig
    ) -> None:
        bands = rec_config.bands
        assert (bands["not_yet_due"], bands["approaching"], bands["likely_due"]) == (
            0.70, 1.00, 1.50
        )


class TestRecencyConfidence:
    def test_full_confidence_up_to_the_cap(self, rec_config: RecommendationConfig) -> None:
        for ratio in [0.5, 1.0, 1.5]:
            assert recency_confidence(
                ratio, rec_config.bands, rec_config.overdue_confidence_decay
            ) == pytest.approx(1.0)

    def test_decays_beyond_the_cap(self, rec_config: RecommendationConfig) -> None:
        """This is what stops the ranking collapsing. 494 of the 1,000 purchase rows in
        this dataset sit above a due ratio of 1.50, because frequencies are short
        (4-33 days) against days-since of 7-45. Without the decay, half the catalogue
        ties at a due score of 1.0 and the ordering becomes arbitrary."""
        decay = rec_config.overdue_confidence_decay
        values = [recency_confidence(r, rec_config.bands, decay) for r in (2.0, 3.0, 5.0)]
        assert values == sorted(values, reverse=True)
        assert values[0] < 1.0

    def test_very_stale_items_rank_below_genuinely_due_ones(
        self, rec_config: RecommendationConfig, by_sku: dict[str, Product],
        preferences: RetailerPreferences,
    ) -> None:
        import dataclasses

        prefs = dataclasses.replace(preferences, purchase_frequency_days=10)
        due = score_replenishment(
            product=by_sku["P001"],
            record=make_record("P001", last=10, previous=10, monthly=10, days_since=12),
            preferences=prefs, snapshot=make_snapshot("P001", 134),
            basket_max_monthly=10, config=rec_config,
        )
        abandoned = score_replenishment(
            product=by_sku["P002"],
            record=make_record("P002", last=10, previous=10, monthly=10, days_since=45),
            preferences=prefs, snapshot=make_snapshot("P002", 91),
            basket_max_monthly=10, config=rec_config,
        )
        assert due.score > abandoned.score


class TestWeightRedistribution:
    def test_missing_feature_does_not_score_as_zero(self) -> None:
        """Scoring a data gap as zero punishes the candidate for the gap. The weight is
        redistributed and the omission recorded instead."""
        weights = {"a": 0.5, "b": 0.5}
        with_both, _ = weighted_score({"a": 1.0, "b": 1.0}, weights)
        with_one, missing = weighted_score({"a": 1.0, "b": None}, weights)
        assert with_both == pytest.approx(1.0)
        assert with_one == pytest.approx(1.0)
        assert missing == ("b",)

    def test_all_features_missing_scores_zero(self) -> None:
        score, missing = weighted_score({"a": None, "b": None}, {"a": 0.5, "b": 0.5})
        assert score == 0.0
        assert missing == ("a", "b")


class TestNormalisedDemand:
    def test_scales_within_the_basket(self) -> None:
        assert normalised_demand(5, 10) == pytest.approx(0.5)
        assert normalised_demand(10, 10) == pytest.approx(1.0)

    def test_empty_basket_is_zero_not_a_crash(self) -> None:
        assert normalised_demand(5, 0) == 0.0


class TestReplenishmentCandidate:
    def test_carries_the_facts_behind_the_claim(
        self, by_sku: dict[str, Product], preferences: RetailerPreferences,
        rec_config: RecommendationConfig,
    ) -> None:
        """The agent is given data points, not a pre-written sentence. It has no number
        to quote that is not in here."""
        candidate = score_replenishment(
            product=by_sku["P001"],
            record=make_record("P001", last=12, previous=8, monthly=14, days_since=6),
            preferences=preferences, snapshot=make_snapshot("P001", 134),
            basket_max_monthly=14, config=rec_config,
        )
        assert candidate.opportunity_type is OpportunityType.REPLENISHMENT
        assert candidate.facts["last_order_quantity_units"] == 12
        assert candidate.facts["days_since_last_order"] == 6
        assert candidate.facts["purchase_frequency_days"] == 5
        assert candidate.facts["quantity_trend"] == "increasing"
        assert ReasonCode.PURCHASE_HISTORY in candidate.reason_codes

    def test_never_claims_the_retailer_has_run_out(
        self, by_sku: dict[str, Product], preferences: RetailerPreferences,
        rec_config: RecommendationConfig,
    ) -> None:
        """Purchase history is what they bought in, not what is on the shelf. The
        explanation must not assert a stockout."""
        candidate = score_replenishment(
            product=by_sku["P001"],
            record=make_record("P001", last=12, previous=8, monthly=14, days_since=40),
            preferences=preferences, snapshot=make_snapshot("P001", 134),
            basket_max_monthly=14, config=rec_config,
        )
        lowered = candidate.explanation.lower()
        for forbidden in ("run out", "out of stock", "empty", "exhausted", "no stock"):
            assert forbidden not in lowered

    def test_low_stock_is_flagged_on_the_candidate(
        self, by_sku: dict[str, Product], preferences: RetailerPreferences,
        rec_config: RecommendationConfig,
    ) -> None:
        candidate = score_replenishment(
            product=by_sku["P006"],
            record=make_record("P006", last=10, previous=10, monthly=10, days_since=20),
            preferences=preferences,
            snapshot=make_snapshot("P006", 6, StockStatus.LOW_STOCK),
            basket_max_monthly=10, config=rec_config,
        )
        assert ReasonCode.LOW_STOCK_LIMITED in candidate.reason_codes
        assert candidate.available_stock_units == 6

    def test_missing_inventory_is_not_orderable(
        self, by_sku: dict[str, Product], preferences: RetailerPreferences,
        rec_config: RecommendationConfig,
    ) -> None:
        candidate = score_replenishment(
            product=by_sku["P001"],
            record=make_record("P001", last=10, previous=10, monthly=10, days_since=10),
            preferences=preferences, snapshot=None,
            basket_max_monthly=10, config=rec_config,
        )
        assert not candidate.is_orderable
        assert "stock_availability" in candidate.missing_features


class TestOpportunityCandidate:
    def test_explicit_opportunity_outranks_mere_brand_affinity(
        self, by_sku: dict[str, Product], preferences: RetailerPreferences,
        rec_config: RecommendationConfig,
    ) -> None:
        named = score_opportunity(
            product=by_sku["P001"], opportunity=preferences.opportunity,
            preferences=preferences, snapshot=make_snapshot("P001", 134),
            purchased_sku_ids=frozenset({"P002"}),
            purchased_categories=frozenset({"Coconut oil"}),
            kind=OpportunityType.TRADE_UP, config=rec_config,
            source_record=make_record("P002", last=8, previous=6, monthly=9, days_since=12),
        )
        incidental = score_opportunity(
            product=by_sku["P019"], opportunity=preferences.opportunity,
            preferences=preferences, snapshot=make_snapshot("P019", 50),
            purchased_sku_ids=frozenset({"P002"}),
            purchased_categories=frozenset({"Coconut oil"}),
            kind=OpportunityType.CROSS_SELL, config=rec_config,
        )
        assert named.score > incidental.score
        assert ReasonCode.EXPLICIT_OPPORTUNITY in named.reason_codes

    def test_trade_up_explains_the_pack_difference(
        self, by_sku: dict[str, Product], preferences: RetailerPreferences,
        rec_config: RecommendationConfig,
    ) -> None:
        candidate = score_opportunity(
            product=by_sku["P001"], opportunity=preferences.opportunity,
            preferences=preferences, snapshot=make_snapshot("P001", 134),
            purchased_sku_ids=frozenset({"P002"}),
            purchased_categories=frozenset({"Coconut oil"}),
            kind=OpportunityType.TRADE_UP, config=rec_config,
            source_record=make_record("P002", last=8, previous=6, monthly=9, days_since=12),
        )
        assert ReasonCode.LARGER_PACK_AVAILABLE in candidate.reason_codes
        assert candidate.facts["trade_up_from_sku"] == "P002"
        assert "500 ml" in candidate.explanation

    def test_already_purchased_loses_the_novelty_credit(
        self, by_sku: dict[str, Product], preferences: RetailerPreferences,
        rec_config: RecommendationConfig,
    ) -> None:
        kwargs = dict(
            product=by_sku["P009"],
            opportunity=Opportunity(OpportunityType.CROSS_SELL, "Saffola Oats cross-sell",
                                    target_sku_ids=("P009", "P010")),
            preferences=preferences, snapshot=make_snapshot("P009", 40),
            purchased_categories=frozenset({"Foods"}),
            kind=OpportunityType.CROSS_SELL, config=rec_config,
        )
        new = score_opportunity(purchased_sku_ids=frozenset(), **kwargs)
        owned = score_opportunity(purchased_sku_ids=frozenset({"P009"}), **kwargs)
        assert new.score > owned.score
        assert ReasonCode.NOT_REGULARLY_PURCHASED in new.reason_codes
        assert ReasonCode.NOT_REGULARLY_PURCHASED not in owned.reason_codes


class TestSelection:
    def _candidate(self, sku, kind, score, stock=50, status=StockStatus.AVAILABLE):
        from app.domain.rules.recommendation_rules import RecommendationCandidate

        return RecommendationCandidate(
            sku_id=sku, product_name=sku, pack_size="x", opportunity_type=kind,
            score=score, reason_codes=(), explanation="",
            available_stock_units=stock, stock_status=status,
        )

    def test_out_of_stock_is_filtered_not_merely_penalised(
        self, rec_config: RecommendationConfig
    ) -> None:
        """Availability is a hard filter. A top-scoring unavailable SKU must not be
        offered as orderable at all."""
        chosen = select_final([
            self._candidate("P006", OpportunityType.REPLENISHMENT, 0.99, 0,
                            StockStatus.OUT_OF_STOCK),
            self._candidate("P001", OpportunityType.REPLENISHMENT, 0.50),
        ], rec_config)
        assert [c.sku_id for c in chosen] == ["P001"]

    def test_the_filter_runs_before_the_caps(
        self, rec_config: RecommendationConfig
    ) -> None:
        """An unavailable cross-sell must not consume the single cross-sell slot and
        leave the call with nothing to offer."""
        chosen = select_final([
            self._candidate("P012", OpportunityType.CROSS_SELL, 0.95, 0,
                            StockStatus.OUT_OF_STOCK),
            self._candidate("P009", OpportunityType.CROSS_SELL, 0.60),
        ], rec_config)
        assert [c.sku_id for c in chosen] == ["P009"]

    def test_respects_the_overall_cap(self, rec_config: RecommendationConfig) -> None:
        chosen = select_final([
            self._candidate(f"P{i:03d}", OpportunityType.REPLENISHMENT, 0.9 - i / 100)
            for i in range(1, 9)
        ], rec_config)
        assert len(chosen) <= int(rec_config.limits["max_recommendations"])

    def test_at_most_one_new_product_pitch(self, rec_config: RecommendationConfig) -> None:
        chosen = select_final([
            self._candidate("P012", OpportunityType.CROSS_SELL, 0.90),
            self._candidate("P013", OpportunityType.CROSS_SELL, 0.85),
            self._candidate("P014", OpportunityType.CROSS_SELL, 0.80),
        ], rec_config)
        assert sum(c.opportunity_type is OpportunityType.CROSS_SELL for c in chosen) == 1

    def test_low_scores_stay_quiet(self, rec_config: RecommendationConfig) -> None:
        """Padding a call with weak suggestions is worse than offering nothing."""
        assert select_final(
            [self._candidate("P001", OpportunityType.CROSS_SELL, 0.01)], rec_config
        ) == []

    def test_a_sku_is_never_offered_twice_under_two_labels(
        self, rec_config: RecommendationConfig
    ) -> None:
        chosen = select_final([
            self._candidate("P001", OpportunityType.REPLENISHMENT, 0.80),
            self._candidate("P001", OpportunityType.TRADE_UP, 0.75),
        ], rec_config)
        assert [c.sku_id for c in chosen] == ["P001"]

    def test_ranking_is_deterministic(self, rec_config: RecommendationConfig) -> None:
        """Equal scores must break ties stably, or the console reshuffles on refresh."""
        tied = [
            self._candidate("P003", OpportunityType.REPLENISHMENT, 0.5),
            self._candidate("P001", OpportunityType.REPLENISHMENT, 0.5),
            self._candidate("P002", OpportunityType.REPLENISHMENT, 0.5),
        ]
        assert [c.sku_id for c in select_final(tied, rec_config)] == ["P001", "P002", "P003"]


class TestConfidenceIsMultiplicative:
    """Regression guard for a scoring flaw found during development.

    With recency_confidence as a fourth additive feature at weight 0.15, a SKU last
    bought 45 days ago on a 10-day cycle (due ratio 4.5, confidence 0.25) scored 0.8875
    while one genuinely at its reorder point (ratio 1.2, confidence 1.0) scored 0.88.
    The saturated due ramp gained more than the decay took away, so the decay never
    changed an ordering -- it just looked like it was working.
    """

    def test_overdue_items_rank_below_genuinely_due_ones_at_every_horizon(
        self, by_sku: dict[str, Product], preferences: RetailerPreferences,
        rec_config: RecommendationConfig,
    ) -> None:
        import dataclasses

        prefs = dataclasses.replace(preferences, purchase_frequency_days=10)
        due = score_replenishment(
            product=by_sku["P001"],
            record=make_record("P001", last=10, previous=10, monthly=10, days_since=12),
            preferences=prefs, snapshot=make_snapshot("P001", 134),
            basket_max_monthly=10, config=rec_config,
        )
        for days in (30, 45, 90, 365):
            stale = score_replenishment(
                product=by_sku["P002"],
                record=make_record("P002", last=10, previous=10, monthly=10,
                                   days_since=days),
                preferences=prefs, snapshot=make_snapshot("P002", 91),
                basket_max_monthly=10, config=rec_config,
            )
            assert due.score > stale.score, f"failed at {days} days since last order"

    def test_the_decay_is_visible_in_the_facts(
        self, by_sku: dict[str, Product], preferences: RetailerPreferences,
        rec_config: RecommendationConfig,
    ) -> None:
        candidate = score_replenishment(
            product=by_sku["P001"],
            record=make_record("P001", last=10, previous=10, monthly=10, days_since=45),
            preferences=preferences, snapshot=make_snapshot("P001", 134),
            basket_max_monthly=10, config=rec_config,
        )
        assert candidate.facts["recency_confidence"] < 1.0
        assert candidate.facts["due_score"] < 1.0
