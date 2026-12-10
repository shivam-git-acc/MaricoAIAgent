"""Two calls to the same shop, a week apart.

Everything else about this agent's memory lives inside one call: the message window,
the open offers, the products struck off after a no. Hang up and it is all gone, which
is fine for a transcript and wrong for a relationship. A retailer who declined Livon on
Tuesday and gets asked about Livon on the following Tuesday has learned that nobody is
listening, and that is the whole impression a telecaller is there to avoid.

So the refusal is written against the retailer and read by the next call's briefing.
"""

from __future__ import annotations

import datetime as dt

import pytest

pytestmark = pytest.mark.anyio

RETAILER = "R043"


async def answers_the_phone(caller):
    """The call opens on identity, as every call does: nothing about the retailer's
    book is said or ranked until they confirm who they are."""
    await caller.start(RETAILER)
    await caller.says("haan main hi bol raha hoon")


async def ranked(caller) -> set[str]:
    context = await caller.context()
    return {item["sku_id"] for item in context.agent_context.recommendations}


class TestARefusalSurvivesTheHangup:
    async def test_the_refusal_is_written_down(self, caller, services) -> None:
        await answers_the_phone(caller)
        offered = await ranked(caller)
        await caller.declines_the_suggestions()

        resting = await services.suggestion_memory.suppressed(
            RETAILER, as_of=services.clock.as_of()
        )
        assert resting, "a call where everything was refused recorded nothing"
        assert set(resting) <= offered, "it recorded products never actually put to them"

    async def test_the_next_call_does_not_ask_again(
        self, caller, services
    ) -> None:
        await answers_the_phone(caller)
        await caller.declines_the_suggestions()
        refused = set(
            await services.suggestion_memory.suppressed(
                RETAILER, as_of=services.clock.as_of()
            )
        )

        # A fresh call to the same shop, from the same console. Nothing is carried
        # over in memory: the second briefing is built from the database alone.
        caller.session_id = None
        await answers_the_phone(caller)
        again = await ranked(caller)

        assert not (refused & again), "the next call pitched what was just refused"

    async def test_it_is_a_rest_and_not_a_ban(self, caller, services) -> None:
        """A shopkeeper who said no in November because the shelf was full is a
        different shopkeeper in March. The refusal decays; it does not blacklist."""
        await answers_the_phone(caller)
        await caller.declines_the_suggestions()

        far_future = services.clock.as_of() + dt.timedelta(days=200)
        assert await services.suggestion_memory.suppressed(
            RETAILER, as_of=far_future
        ) == {}

    async def test_an_offer_they_accepted_is_not_held_against_them(
        self, caller, services
    ) -> None:
        """Only a no rests. A product they said yes to must be free to come round
        again -- that is replenishment, which is most of the book."""
        await answers_the_phone(caller)
        await caller.says("Saffola Masala Oats ke 20 sachet bhej do")

        resting = await services.suggestion_memory.suppressed(
            RETAILER, as_of=services.clock.as_of()
        )
        assert "P011" not in resting
