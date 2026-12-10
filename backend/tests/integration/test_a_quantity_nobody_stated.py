"""The last fact in an order line a model could simply invent.

"Parachute 500 ml bhej dijiye" carries no number. A live call turned it into a line for
one piece -- one bottle of coconut oil to a kirana store -- and said "note kar liya ji"
without reading the figure back, so the retailer had nothing to catch.

Everything else on a line was already guarded: the SKU must resolve, stock must be
looked up, the price comes from the catalogue, consent is read from the retailer's own
words. The amount was not. Now an amount nobody stated falls back to the retailer's own
last order and is reported as an anchor, so the agent has to say the number aloud and
say where it came from.
"""

from __future__ import annotations

import pytest

from app.infrastructure.mcp.client import InProcessToolAdapter
from app.infrastructure.mcp.tool_registry import ToolContext

pytestmark = pytest.mark.anyio

# R043 has a purchase record for these; P001 and P002 it has never bought,
# which is what makes them the "nothing to anchor on" cases.
OATS = "P011"
NEVER_BOUGHT = "P001"


async def add(context: ToolContext, **arguments):
    result = await InProcessToolAdapter(context).call_tool("add_order_item", arguments)
    return result.data


@pytest.fixture
async def context(services, call_session_factory):
    session = await call_session_factory()
    return ToolContext(services=services, session=session)


class TestANumberTheRetailerNeverGave:
    async def test_it_does_not_stand(self, context) -> None:
        context.utterance = "Saffola Masala Oats bhej dijiye"
        result = await add(context, sku_id=OATS, quantity=1, unit="sachet")
        assert result.get("line", {}).get("quantity_units") != 1

    async def test_it_falls_back_to_their_own_last_order(self, context) -> None:
        context.utterance = "Saffola Masala Oats bhej dijiye"

        result = await add(context, sku_id=OATS, quantity=1, unit="sachet")

        history = await context.retailer_context()
        assert result["added"] is True
        assert result["line"]["quantity_units"] == history.last_order_units(OATS)

    async def test_the_agent_is_told_to_say_the_number_out_loud(self, context) -> None:
        """A substituted figure the retailer never hears is no better than an invented
        one -- they confirm an amount they were never told."""
        context.utterance = "Saffola Masala Oats bhej dijiye"

        result = await add(context, sku_id=OATS, quantity=1, unit="sachet")

        assert result["quantity_anchor"]
        assert "did not state this quantity" in result["next_step"]


class TestAmountsThatAreGenuinelyTheirs:
    async def test_a_number_in_their_words_is_used_as_given(self, context) -> None:
        context.utterance = "Saffola Masala Oats ke 12 sachet bhej do"
        result = await add(context, sku_id=OATS, quantity=12, unit="sachet")
        assert result["line"]["quantity_units"] == 12

    async def test_a_pack_size_is_not_mistaken_for_a_count(self, context) -> None:
        """"200 ml bhej do" names a pack, not two hundred of anything -- so this must
        still read as "no amount stated" rather than as an amount of 200."""
        context.utterance = "Livon Serum 50 ml bhej dijiye"

        result = await add(context, sku_id="P013", quantity=1, unit="piece")

        assert result["added"] is True
        assert result["line"]["quantity_units"] not in (50, 1)
        assert result.get("quantity_anchor"), "it was treated as unstated, correctly"

    async def test_their_own_history_reference_still_resolves(self, context) -> None:
        context.utterance = "Saffola Masala Oats pichhli baar jitna bhej do"

        result = await add(
            context,
            sku_id=OATS,
            quantity_text="pichhli baar jitna",
            unit="sachet",
        )

        history = await context.retailer_context()
        assert result["line"]["quantity_units"] == history.last_order_units(OATS)

    async def test_a_quantity_written_as_words_counts_as_stated(self, context) -> None:
        context.utterance = "Saffola Masala Oats ke dus sachet bhej do"
        result = await add(
            context, sku_id=OATS, quantity=10, unit="sachet",
            quantity_text="dus sachet",
        )
        assert result["line"]["quantity_units"] == 10

    async def test_a_measure_they_stated_is_not_mistaken_for_an_invention(
        self, context
    ) -> None:
        """"8 litre" is the retailer's own figure even though it is not a count.

        ``stated_counts`` skips a numeral followed by a measurement unit, because "200
        ml bhej do" names a pack rather than ordering two hundred bottles. That is the
        right reading for a pack size and the wrong one here: the workbook's own rule
        converts ten litres of Saffola into ten one-litre packs, and the ten came from
        the retailer. The guard checks the pair the agent reported -- the number and
        its unit together -- against what was actually said.
        """
        context.utterance = "Saffola Active 8 litre bhej do"

        result = await add(context, sku_id="P008", quantity=8, unit="litre")

        assert result["line"]["quantity_units"] == 8
        assert not result.get("quantity_anchor"), "their own measure needs no anchor"

    async def test_a_measure_nobody_stated_is_still_caught(self, context) -> None:
        """A measurement unit is not a way around the guard.

        The pair has to be theirs, not just the unit. Here the agent reports one litre
        of an oil the retailer asked for without any amount at all, and one litre to a
        kirana store is the same invention as one bottle was. R043 has never bought
        this oil, so there is nothing to anchor on either and the amount is asked for.
        """
        context.utterance = "Saffola Active bhej dijiye"

        result = await add(context, sku_id="P008", quantity=1, unit="litre")

        assert result["added"] is False
        assert result.get("ask_retailer"), "the invented litre was not written"


class TestWithNothingToAnchorOn:
    async def test_a_product_they_have_never_bought_asks_instead(self, context) -> None:
        """No history, so no honest number exists. Asking is the right end to this."""
        context.utterance = "wo bhi bhej dijiye"
        history = await context.retailer_context()
        assert history.last_order_units(NEVER_BOUGHT) is None

        result = await add(context, sku_id=NEVER_BOUGHT, quantity=1, unit="piece")

        assert result["added"] is False
        assert result.get("ask_retailer"), "it asks for the amount rather than guessing"
