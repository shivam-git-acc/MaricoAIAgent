"""Acting on what the retailer meant, in a language no pattern matches.

The rules read Hindi and romanised Hinglish. Seventy of the hundred retailers in the
dataset prefer something else, and there is not one Tamil, Telugu or Bengali character
in any pattern in the codebase. Every behaviour built on matching -- they are already
stocked, they want to hang up, it is the wrong number -- was therefore dead for most
of the book.

So the agent reports the meaning instead, through ``note_retailer_signal``, in
whatever language the call is happening in; the deterministic rules act on the typed
value. The patterns stay as the fast path and as the deterministic agent's own
vocabulary, since it has no model to ask.

These tests drive the signal directly, the way a model would report it, so they prove
the orchestrator acts on meaning rather than on spelling.
"""

from __future__ import annotations

import pytest

from app.application.ports.agent_port import AgentContext, AgentTurnResult, ToolRequest
from app.domain.enums import CallOutcome, ConversationStatus, Speaker

pytestmark = pytest.mark.usefixtures("imported")

RETAILER = "R043"


class _Reporting:
    """An agent that reports one signal and then says something bland.

    Stands in for the model: what matters is the typed report, not the sentence.
    """

    provider_name = "scripted"

    def __init__(self, trigger: str, **signal) -> None:
        self._trigger = trigger
        self._signal = signal
        self._reported = False

    def _latest(self, context: AgentContext) -> str:
        for message in reversed(context.messages):
            if message.speaker is Speaker.RETAILER:
                return message.content
        return ""

    async def process_turn(self, context: AgentContext) -> AgentTurnResult:
        if not self._reported and self._latest(context) == self._trigger:
            self._reported = True
            return AgentTurnResult(
                kind="tool_calls",
                tool_calls=[ToolRequest(
                    call_id="c1", name="note_retailer_signal", arguments=self._signal
                )],
            )
        return AgentTurnResult(kind="final", text="Theek hai ji.")


async def run(services, retailer_id: str, utterance: str, **signal):
    """One call, one turn, with the agent reporting the given signal."""
    from app.application.services.conversation_service import ConversationService

    service = ConversationService(services, _Reporting(utterance, **signal))
    opening = await service.start_call(retailer_id)
    session_id = opening.session.session_id
    await service.handle_message(session_id, "haan main hi bol raha hoon")
    return await service.handle_message(session_id, utterance)


class TestHangingUpInTamil:
    async def test_the_call_ends(self, services):
        """"நான் போனை வைக்கிறேன்" -- I am putting the phone down. No pattern in the
        codebase matches a character of it."""
        outcome = await run(
            services, RETAILER, "நான் போனை வைக்கிறேன்", wants_to_end_call=True
        )

        assert outcome.session.status.is_terminal
        assert outcome.session.outcome is CallOutcome.NO_ORDER_REFUSED


class TestTheWrongNumberInBengali:
    async def test_the_call_ends_as_a_wrong_retailer(self, services):
        from app.application.services.conversation_service import ConversationService

        service = ConversationService(
            services, _Reporting("ভুল নম্বর", not_the_retailer=True)
        )
        opening = await service.start_call(RETAILER)
        outcome = await service.handle_message(
            opening.session.session_id, "ভুল নম্বর"
        )

        assert outcome.session.outcome is CallOutcome.WRONG_RETAILER
        assert outcome.session.status is ConversationStatus.COMPLETED
        assert outcome.session.identity_confirmed is False


class TestAlreadyStockedInTelugu:
    async def test_the_products_are_not_pitched_again(self, services):
        outcome = await run(
            services, RETAILER, "అన్నీ స్టాక్ ఉన్నాయి",
            has_stock_already=True, about_sku_ids=["P001", "P017"],
        )

        session = outcome.session
        assert "P001" in session.declined_skus
        assert "P017" in session.declined_skus
        assert not session.status.is_terminal, "being stocked is not a reason to hang up"
