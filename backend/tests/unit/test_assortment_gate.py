"""The rule that stops a call closing on the first thing the retailer agreed to.

Two live calls shaped this. In the first, the agent took an order, heard "nahi" to the
next suggestion, and went straight to the read-back -- the cross-sell never happened,
because a full cart and a refusal both make closing feel right. In the second, with a
cross-sell gate in place, it offered exactly one new product, got a yes, and closed --
leaving the two highest-ranked replenishments unasked. Satisfying a minimum is not
selling.

So the obligation is the whole ranked list, not one product from it, and it is enforced
by withholding the read-back rather than asked for in the prompt. The model still
chooses which product and what to say; it no longer chooses whether to ask.
"""

from __future__ import annotations

import datetime as dt

from app.application.orchestration.context_builder import (
    ASSORTMENT_GATE_MESSAGE_CEILING,
    SUGGESTIONS_PER_CALL,
    _unoffered_recommendation,
)
from app.application.orchestration.tool_policy import ToolPolicy
from app.domain.entities import ConversationSession
from app.domain.enums import ConversationStatus, OpportunityType

NOW = dt.datetime(2026, 11, 20, 11, 0, tzinfo=dt.UTC)


def session(**kwargs) -> ConversationSession:
    return ConversationSession(
        session_id="s1",
        retailer_id="R043",
        distributor_id="D005",
        status=ConversationStatus.ACTIVE,
        identity_confirmed=True,
        **kwargs,
    )


def rec(sku_id: str, kind: OpportunityType, name: str) -> dict:
    return {"sku_id": sku_id, "type": kind.value, "display_name": name}


CROSS = rec("P005", OpportunityType.CROSS_SELL, "Parachute Advansed Aloe Vera 200 ml")
REFILL = rec("P011", OpportunityType.REPLENISHMENT, "Saffola Masala Oats 40 g")
THIRD = rec("P019", OpportunityType.CROSS_SELL, "Saffola Honey 500 g")


class TestWhatIsStillOwed:
    def test_the_top_of_the_list_is_owed_first(self) -> None:
        assert _unoffered_recommendation([REFILL, CROSS], session(), 4) == REFILL

    def test_replenishments_count(self) -> None:
        """A product they already stock and are due to reorder is the likeliest line in
        the call. An earlier version of this gate skipped them to find a cross-sell,
        which is how a three-line order became a one-line order."""
        assert _unoffered_recommendation([REFILL], session(), 4) == REFILL

    def test_an_empty_ranked_list_owes_nothing(self) -> None:
        assert _unoffered_recommendation([], session(), 4) is None

    def test_an_offered_product_is_settled(self) -> None:
        """Whatever the retailer answered. The obligation is the asking."""
        asked = session(offered_skus=["P011"])
        assert _unoffered_recommendation([REFILL, CROSS], asked, 4) == CROSS

    def test_a_declined_product_is_settled(self) -> None:
        asked = session(declined_skus=["P011"])
        assert _unoffered_recommendation([REFILL, CROSS], asked, 4) == CROSS

    def test_a_product_in_the_order_is_settled(self) -> None:
        """They did not just hear about it, they bought it."""
        owed = _unoffered_recommendation([REFILL, CROSS], session(), 4, in_cart={"P011"})
        assert owed == CROSS

    def test_it_returns_the_ranked_entry_not_just_a_name(self) -> None:
        """Both agents are told which product the call owes, rather than each working
        it out again from a list that does not show what has already been refused."""
        owed = _unoffered_recommendation([CROSS], session(), 4)
        assert owed["sku_id"] == "P005"
        assert owed["display_name"] == "Parachute Advansed Aloe Vera 200 ml"


class TestTheGateAlwaysOpens:
    """Three independent stops. A gate that can hold a call open is worse than an
    unasked question."""

    def test_the_suggestion_cap_ends_it(self) -> None:
        """The ranked list is a top-three window over a larger pool and refills as
        products are declined, so counting what is still ranked would never terminate.
        The obligation is counted in questions asked."""
        asked = session(offered_skus=["P001", "P002"], declined_skus=["P003"])
        assert len({"P001", "P002", "P003"}) == SUGGESTIONS_PER_CALL
        assert _unoffered_recommendation([CROSS, REFILL, THIRD], asked, 4) is None

    def test_just_below_the_cap_it_still_applies(self) -> None:
        asked = session(offered_skus=["P001", "P002"])
        assert _unoffered_recommendation([CROSS], asked, 4) == CROSS

    def test_an_offer_that_was_also_declined_counts_once(self) -> None:
        """Offered then refused is one question, not two, or a retailer who says no
        twice would be closed out after a single suggestion."""
        asked = session(offered_skus=["P001", "P002"], declined_skus=["P001", "P002"])
        assert _unoffered_recommendation([CROSS], asked, 4) == CROSS

    def test_a_long_call_is_not_held_up(self) -> None:
        owed = _unoffered_recommendation([CROSS], session(), ASSORTMENT_GATE_MESSAGE_CEILING)
        assert owed is None

    def test_it_still_applies_just_below_the_ceiling(self) -> None:
        owed = _unoffered_recommendation(
            [CROSS], session(), ASSORTMENT_GATE_MESSAGE_CEILING - 1
        )
        assert owed == CROSS


class TestWhatThePolicyDoesWithIt:
    def decide(self, **kwargs):
        base = {
            "status": ConversationStatus.ACTIVE,
            "identity_confirmed": True,
            "order_has_lines": True,
            "order_has_live_consent": False,
        }
        return ToolPolicy().decide(**{**base, **kwargs})

    def test_the_read_back_is_withheld_while_something_is_owed(self) -> None:
        decision = self.decide(assortment_untried="Saffola Masala Oats 40 g")
        assert "request_order_confirmation" not in decision.allowed

    def test_the_reason_names_the_product_and_the_way_out(self) -> None:
        """A withheld tool with no reason is a silent failure."""
        decision = self.decide(assortment_untried="Saffola Masala Oats 40 g")
        reason = decision.withheld["request_order_confirmation"]
        assert "Saffola Masala Oats 40 g" in reason
        assert "offer_product" in reason

    def test_the_read_back_is_allowed_once_nothing_is_owed(self) -> None:
        assert "request_order_confirmation" in self.decide(
            assortment_untried=None
        ).allowed

    def test_an_empty_order_still_reads_as_empty(self) -> None:
        """Two reasons can apply at once; the one the agent can act on first must not
        be masked by the other."""
        decision = self.decide(order_has_lines=False, assortment_untried="X")
        assert "nothing in the order" in decision.withheld["request_order_confirmation"]

    def test_nothing_else_is_withheld_by_the_gate(self) -> None:
        """The gate delays the read-back; it does not freeze the call."""
        gated = self.decide(assortment_untried="X")
        for tool in ("add_order_item", "check_inventory", "end_call", "offer_product"):
            assert tool in gated.allowed

    def test_submission_is_not_reachable_around_the_gate(self) -> None:
        assert "submit_confirmed_order" not in self.decide(
            assortment_untried="X"
        ).allowed
