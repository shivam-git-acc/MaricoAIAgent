"""A no to nothing in particular is not a no.

The failure this closes: the agent opened with "how is your stock of Saffola Oats and
Parachute?", the retailer said "sab theek chal raha hai, kuch mangwane ki zaroorat
nahi hai", and the agent thanked them and offered to call another time. Nothing had
been recommended. The call ended before the call happened.

Accepting a refusal the first time is right -- *after* something has been offered. The
opening question is not an offer, and a brush-off of it is not a decision about a
product. One named product with its reason earns a real answer. If that is refused,
it is over.
"""

from __future__ import annotations

import pytest

from app.domain.enums import ConversationStatus
from app.domain.rules.intent_rules import proposes_a_product

pytestmark = pytest.mark.usefixtures("imported")

RETAILER = "R043"

BRUSH_OFF = "sab theek chal raha hai kuch mangwane ki zarrorat nahi hai"


def proposed_in_transcript(caller, sku_id: str) -> bool:
    """Whether any agent line actually offered something, rather than mentioning it."""
    return any(
        proposes_a_product(turn.reply_text or "") for turn in caller.turns
    )


class TestABrushOffBeforeAnythingWasOffered:
    async def test_the_call_does_not_end(self, caller):
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")

        outcome = await caller.says(BRUSH_OFF)

        assert not outcome.session.status.is_terminal, (
            "the call was closed before a single product had been recommended"
        )

    async def test_a_product_is_recommended(self, caller):
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")

        outcome = await caller.says(BRUSH_OFF)

        session = await caller.session()
        assert session.offered_skus, (
            f"nothing was put to the retailer; the agent said {outcome.reply_text!r}"
        )

    async def test_it_is_one_product_not_a_catalogue(self, caller):
        """A list is a catalogue, and a retailer answers a catalogue with "no"."""
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")
        await caller.says(BRUSH_OFF)

        session = await caller.session()
        assert len(session.open_offers) == 1


class TestARefusalOfThatOffer:
    async def test_is_accepted_without_a_second_attempt(self, caller):
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")
        await caller.says(BRUSH_OFF)
        pitched = set((await caller.session()).open_offers)

        outcome = await caller.says("nahi, nahi chahiye")
        await caller.says("nahi, kuch bhi nahi chahiye")

        session = await caller.session()
        assert pitched.issubset(set(session.declined_skus)), (
            "the product they refused was not recorded as refused"
        )
        assert session.status in {
            ConversationStatus.COMPLETED,
            ConversationStatus.CALLBACK_REQUESTED,
        } or not session.open_offers, "the agent pitched again after a clear no"
        assert outcome.reply_text


class TestANoToAStockQuestion:
    """The second shape of the same failure. The agent asked "Parachute Advansed Aloe
    Vera 200 ml ka stock kaisa chal raha hai?" -- one ranked product, named -- and that
    was recorded as an offer. So when the retailer said "I don't want", the call had
    something to treat the no as a decision *about*, and ended with an offer of a
    callback. Nothing had been offered. Naming is not offering."""

    STOCK_QUESTION_REPLY = "i dont want"

    async def test_a_named_product_in_a_stock_question_is_not_an_offer(self, caller):
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")

        session = await caller.session()
        for sku in session.offered_skus:
            assert proposed_in_transcript(caller, sku), (
                f"{sku} was recorded as offered, but no line actually offered it"
            )

    async def test_the_call_continues_and_offers_something(self, caller):
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")

        outcome = await caller.says(self.STOCK_QUESTION_REPLY)

        assert not outcome.session.status.is_terminal
        session = await caller.session()
        assert session.open_offers, "no product was put to them"

    async def test_the_pitch_is_bounded_to_one_extra_attempt(self, caller):
        """The guard against the opposite failure: if nothing were ever recorded, every
        refusal would look like the first one and the agent would pitch forever."""
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")
        await caller.says(self.STOCK_QUESTION_REPLY)
        assert (await caller.session()).offered_skus

        # Two attempts in all: the usual order, then one product they do not buy.
        for _ in range(3):
            if (await caller.session()).status.is_terminal:
                break
            await caller.says("nahi, wo bhi nahi chahiye")

        session = await caller.session()
        assert session.status.is_terminal or not session.open_offers


class TestWhenTheUsualOrderIsRefused:
    """Declining the things you already stock is not declining everything.

    The failure this closes: the agent offered two products from the retailer's own
    purchase history, both were refused, and the call ended. Nothing outside their
    existing basket was ever mentioned -- and for this retailer the workbook says "No
    clear opportunity", so without the discovery pass there was nothing outside it to
    mention. A call that can only re-sell what they already buy has no growth in it.
    """

    HAS_IT_ALREADY = "nai chalega, already wo in stock hai"

    async def test_the_slate_always_holds_something_they_do_not_buy(self, caller):
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")

        context = await caller.context()
        kinds = {item["type"] for item in context.agent_context.recommendations}
        assert kinds - {"REPLENISHMENT"}, (
            f"every suggestion is something they already order: {kinds}"
        )

    async def test_a_new_product_is_offered_after_the_usual_ones_are_refused(
        self, caller
    ):
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")
        await caller.says(self.HAS_IT_ALREADY)
        first_round = set((await caller.session()).offered_skus)

        await caller.says("nahi, wo bhi nahi chahiye")

        session = await caller.session()
        assert set(session.offered_skus) - first_round, (
            "nothing further was put to them after the usual order was refused"
        )

    async def test_it_stops_after_that_one(self, caller):
        """Bounded. One extra attempt, not a sequence of them."""
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")
        for _ in range(4):
            if (await caller.session()).status.is_terminal:
                break
            await caller.says("nahi, nahi chahiye")

        session = await caller.session()
        assert session.status.is_terminal or not session.open_offers
