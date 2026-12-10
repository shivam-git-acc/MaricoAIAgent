"""A yes belongs to the question that was asked.

From a live call: the agent offered Parachute Advansed Aloe Vera, the retailer said
"haan 10 bhej do", and the order got ten units of Saffola Honey -- while the agent told
them, in correct Hindi, that it had added Aloe Vera. The transcript reads perfectly and
the line is wrong, so nothing catches it until the retailer is billed.

The orchestrator knows which offer was open when the turn began. That is enough to
refuse the mismatch without reading a sentence.
"""

from __future__ import annotations

import pytest

from app.infrastructure.mcp.client import InProcessToolAdapter
from app.infrastructure.mcp.tool_registry import ToolContext

pytestmark = pytest.mark.anyio

ALOE = "P005"
HONEY = "P019"


async def call_add(context: ToolContext, **arguments):
    result = await InProcessToolAdapter(context).call_tool("add_order_item", arguments)
    return result.data


@pytest.fixture
async def context(services, call_session_factory):
    session = await call_session_factory()
    return ToolContext(services=services, session=session)


class TestAYesIsBilledToTheOfferItAnswered:
    async def test_a_different_sku_after_a_plain_yes_is_refused(self, context) -> None:
        context.session.record_offer([ALOE], now=context.services.clock.now())
        context.utterance = "haan 10 bhej do"

        result = await call_add(context, sku_id=HONEY, quantity=10, unit="piece")

        assert result["added"] is False
        assert result["reason_code"] == "ANSWERED_A_DIFFERENT_PRODUCT"
        assert result["product_on_the_table"] == ALOE

    async def test_the_refusal_names_the_product_they_meant(self, context) -> None:
        context.session.record_offer([ALOE], now=context.services.clock.now())
        context.utterance = "haan 10 bhej do"

        result = await call_add(context, sku_id=HONEY, quantity=10, unit="piece")

        assert "Parachute Advansed Aloe Vera" in result["display_name"]
        assert "product_text" in result["next_step"], "the escape hatch is spelled out"

    async def test_the_offer_that_was_open_is_added_normally(self, context) -> None:
        context.session.record_offer([ALOE], now=context.services.clock.now())
        context.utterance = "haan 10 bhej do"

        result = await call_add(context, sku_id=ALOE, quantity=10, unit="piece")

        assert result["added"] is True
        assert result["line"]["sku_id"] == ALOE


class TestItDoesNotGetInTheWay:
    async def test_product_text_is_always_allowed(self, context) -> None:
        """A retailer who names something else is served by passing their own words;
        that path is how the agent should answer a genuine change of subject."""
        context.session.record_offer([ALOE], now=context.services.clock.now())
        context.utterance = "haan, aur Saffola Honey bhi bhej do"

        result = await call_add(
            context, product_text="Saffola Honey 500 g", quantity=10, unit="piece"
        )

        assert result.get("added") is True

    async def test_with_no_offer_open_nothing_is_second_guessed(self, context) -> None:
        context.utterance = "haan 10 bhej do"
        result = await call_add(context, sku_id=HONEY, quantity=10, unit="piece")
        assert result["added"] is True

    async def test_with_two_offers_open_nothing_is_second_guessed(self, context) -> None:
        """A call juggling several products has no single question to attach a yes to,
        and guessing there would be worse than not guessing."""
        now = context.services.clock.now()
        context.session.record_offer([ALOE, "P011"], now=now)
        context.utterance = "haan 10 bhej do"

        result = await call_add(context, sku_id=HONEY, quantity=10, unit="piece")

        assert result["added"] is True

    async def test_an_offer_made_this_turn_is_not_what_they_answered(self, context) -> None:
        """Offers the agent declared during this turn are its own words, not something
        the retailer has had a chance to reply to."""
        now = context.services.clock.now()
        context.session.record_offer([ALOE], now=now)
        context.session.record_offer([HONEY], now=now)
        context.note_raised([HONEY])
        context.utterance = "haan 10 bhej do"

        result = await call_add(context, sku_id=HONEY, quantity=10, unit="piece")

        assert result["added"] is False
        assert result["product_on_the_table"] == ALOE

    async def test_without_a_clear_yes_nothing_is_refused(self, context) -> None:
        context.session.record_offer([ALOE], now=context.services.clock.now())
        context.utterance = "Saffola Honey ke 10 piece bhej do"

        result = await call_add(context, sku_id=HONEY, quantity=10, unit="piece")

        assert result["added"] is True


class TestItDoesNotStallAnOrdinaryTwoLineCall:
    """The first version refused the second line of every call that had a first.

    An offer stays in ``open_offers`` after it is accepted -- nothing closes it but a
    refusal -- so a product the retailer had already *bought* still read as the question
    on the table, and the next product they agreed to was refused against it. Five
    iterations later the turn hit the ceiling and apologised to the retailer.
    """

    async def test_a_bought_product_is_no_longer_the_open_question(self, context) -> None:
        now = context.services.clock.now()
        context.session.record_offer([ALOE], now=now)
        context.utterance = "haan 10 bhej do"
        first = await call_add(context, sku_id=ALOE, quantity=10, unit="piece")
        assert first["added"] is True

        # Now the agent offers a second product and the retailer agrees to that.
        context.session.record_offer(["P011"], now=now)
        context.raised_skus.clear()
        context.utterance = "haa thoda bhej dijiye"

        second = await call_add(context, sku_id="P011", quantity=6, unit="sachet")

        assert second["added"] is True, second.get("next_step")
