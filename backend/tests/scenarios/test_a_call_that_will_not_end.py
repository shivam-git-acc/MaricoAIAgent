"""The agent that is too polite to hang up.

Found by running the scenario suite against live Gemini rather than the deterministic
agent. Asked three times for nothing -- "nahi, is baar kuch nahi chahiye", then "nahi,
wo bhi nahi chahiye", then "nahi, kuch bhi nahi chahiye" -- the model wrote a perfectly
courteous "theek hai ji, aur kuch chahiye to bata dijiye" and never called ``end_call``.
The retailer had finished the conversation; the session read ACTIVE with no outcome, and
would have gone on reading ACTIVE forever.

CS09's pass criterion is that a refusal is accepted gracefully with no order. Neither
half of that was in danger from the model's manners. What was in danger was the record:
a call with no ending produces no outcome, so it is counted as neither refused nor
placed, and a book of those makes every conversion number wrong.

So the ending is recorded by the orchestrator. The model still writes the goodbye; it
no longer decides whether there is one. These tests use an agent built to behave the
way Gemini behaved, so the backstop is proved without spending a request.
"""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest

from app.application.services.conversation_service import ConversationService
from app.domain.enums import CallOutcome, ConversationStatus
from app.infrastructure.agents.mock_agent import MockAgent

from .conftest import Caller

pytestmark = pytest.mark.anyio

RETAILER = "R043"


class _NeverHangsUp:
    """The deterministic agent with its goodbye taken away.

    Every ``end_call`` is stripped and replaced with a pleasant closing line, which is
    exactly what the live model did of its own accord. Everything else about the agent
    is unchanged, so what these tests exercise is the orchestrator's ending and not a
    different agent's behaviour.
    """

    def __init__(self) -> None:
        self._inner = MockAgent()
        self.swallowed = 0

    @property
    def provider_name(self) -> str:
        return "never-hangs-up"

    async def process_turn(self, context: Any) -> Any:
        result = await self._inner.process_turn(context)
        kept = [call for call in result.tool_calls if call.name != "end_call"]
        if len(kept) == len(result.tool_calls):
            return result
        self.swallowed += 1
        if kept:
            return dataclasses.replace(result, tool_calls=kept)
        return dataclasses.replace(
            result,
            kind="final",
            tool_calls=[],
            text="Theek hai ji, aur kuch chahiye to bata dijiye.",
            proposed_status=None,
        )


@pytest.fixture
def stubborn(services) -> Caller:
    agent = _NeverHangsUp()
    caller = Caller(service=ConversationService(services, agent), services=services)
    caller.agent = agent          # type: ignore[attr-defined]
    return caller


async def refuses_everything(caller) -> None:
    await caller.start(RETAILER)
    await caller.says("haan main hi bol raha hoon")
    await caller.says("nahi, is baar kuch nahi chahiye")
    await caller.says("nahi, wo bhi nahi chahiye")
    await caller.says("nahi, kuch bhi nahi chahiye")


class TestTheCallEndsAnyway:
    async def test_the_agent_really_did_refuse_to_hang_up(self, stubborn) -> None:
        """The premise of every test below: without this the suite would pass for the
        wrong reason, because the deterministic agent closes the call by itself."""
        await refuses_everything(stubborn)

        assert stubborn.agent.swallowed > 0, "nothing was stripped; test proves nothing"

    async def test_an_outcome_is_recorded(self, stubborn) -> None:
        await refuses_everything(stubborn)

        session = await stubborn.session()
        assert session.outcome is CallOutcome.NO_ORDER_REFUSED
        assert session.status is ConversationStatus.COMPLETED
        assert session.ended_at is not None, "an ended call needs an end time"

    async def test_no_order_is_left_behind(self, stubborn) -> None:
        await refuses_everything(stubborn)

        assert await stubborn.order() is None

    async def test_the_retailer_still_gets_the_last_word_spoken_to_them(
        self, stubborn
    ) -> None:
        """The backstop records the ending; it does not swallow the reply. A call that
        closes in silence is worse than one that does not close."""
        await refuses_everything(stubborn)

        assert stubborn.last.reply_text.strip()


class TestWhatItMustNotClose:
    async def test_the_first_no_is_not_the_end(self, stubborn) -> None:
        """A no before anything has been offered is a brush-off of a general question.
        One named product with a reason earns a real answer first."""
        await stubborn.start(RETAILER)
        await stubborn.says("haan main hi bol raha hoon")
        await stubborn.says("nahi, is baar kuch nahi chahiye")

        session = await stubborn.session()
        assert session.outcome is None
        assert session.status in {
            ConversationStatus.ACTIVE,
            ConversationStatus.AWAITING_CLARIFICATION,
        }

    async def test_a_refusal_that_also_asks_something_is_answered_not_closed(
        self, stubborn
    ) -> None:
        """"Nahi, par market mein kya chal raha hai?" declines and asks in one breath.
        Closing on the first half is the rudest possible reading of the second."""
        await stubborn.start(RETAILER)
        await stubborn.says("haan main hi bol raha hoon")
        await stubborn.says("nahi, kuch nahi chahiye")
        await stubborn.says("nahi, wo bhi nahi chahiye")
        await stubborn.says("nahi, par market mein kya chal raha hai aajkal?")

        session = await stubborn.session()
        assert session.outcome is None, "a question was closed over"

    async def test_a_refusal_with_an_order_already_taken_is_not_an_abandonment(
        self, stubborn
    ) -> None:
        """A retailer saying "nahi" to "shall I add the oats?" is finishing an order,
        not cancelling one -- so this must not record NO_ORDER_REFUSED."""
        await stubborn.start(RETAILER)
        await stubborn.says("haan main hi bol raha hoon")
        await stubborn.says("Parachute 500 ml ka 12 piece bhej do")
        await stubborn.says("nahi, wo nahi chahiye")
        await stubborn.says("nahi, bas itna hi")

        order = await stubborn.order()
        assert order is not None and order.lines, "the order was lost"
        session = await stubborn.session()
        assert session.outcome is not CallOutcome.NO_ORDER_REFUSED

    async def test_a_callback_request_is_not_overwritten(self, stubborn) -> None:
        """A callback is already an ending, and a better one than a refusal."""
        await stubborn.start(RETAILER)
        await stubborn.says("haan main hi bol raha hoon")
        await stubborn.says("nahi, abhi nahi chahiye")
        await stubborn.says("nahi, wo bhi nahi, shaam 5 baje call kar lijiye")

        session = await stubborn.session()
        assert session.outcome is not CallOutcome.NO_ORDER_REFUSED
        assert await stubborn.services.callbacks.list()
