"""A retailer's question outranks the agent's script.

From a live call: with the read-back on the table, the retailer asked "kuch aur market
main chal raha hai" -- what else is moving. The agent filed it as a market insight and
replied "ji, note kar liya maine. Kya yeh order place kar doon?" It did not answer, and
it asked the same closing question again at someone who had just asked one of their own.

Two things were wrong. The question read as a *statement* to record rather than a
request to answer; and the ranked list is deliberately absent from the briefing during a
read-back, with nothing saying the agent may still go and fetch it.
"""

from __future__ import annotations

import pytest

from app.domain.enums import ConversationStatus
from app.domain.rules.intent_rules import Intent, detect_intents

RETAILER = "R043"


class TestAskingWhatIsMovingIsAQuestion:
    """Not a market insight. Insights are for what they *tell* you."""

    @pytest.mark.parametrize(
        "utterance",
        [
            "kuch aur market main chal raha hai",
            "aur kya chal raha hai market me",
            "what else is selling well",
            "anything else moving well?",
            "market me kya demand hai",
        ],
    )
    def test_it_reads_as_a_request_for_a_recommendation(self, utterance: str) -> None:
        assert detect_intents(utterance).has(Intent.RECOMMENDATION_REQUEST)

    @pytest.mark.parametrize(
        "utterance",
        [
            "Nihar wale free case de rahe hain",
            "dusri company scheme chala rahi hai",
        ],
    )
    def test_what_they_tell_you_is_still_an_insight(self, utterance: str) -> None:
        """The distinction has to hold both ways, or every competitor mention turns
        into a pitch."""
        assert detect_intents(utterance).has(Intent.MARKET_INFO)


class TestTheBriefingSaysTheListIsReachable:
    async def test_during_a_read_back_the_agent_is_told_it_may_still_fetch(
        self, caller
    ) -> None:
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")
        await caller.says("Parachute 500 ml ka 12 piece bhej do")
        await caller.declines_the_suggestions()
        assert (await caller.session()).status is (
            ConversationStatus.AWAITING_ORDER_CONFIRMATION
        )

        context = (await caller.context()).agent_context

        assert not context.recommendations, "not volunteered during a read-back"
        held = context.turn_hints.get("ranked_list_held_back")
        assert held, "silence here reads as 'there is nothing to say'"
        assert "get_recommendations" in held
        assert "if they ask" in held

    async def test_before_the_read_back_there_is_nothing_to_explain(
        self, caller
    ) -> None:
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")

        context = (await caller.context()).agent_context

        assert context.recommendations
        assert "ranked_list_held_back" not in context.turn_hints


class TestTheAgentAnswersIt:
    async def test_a_question_during_the_read_back_gets_an_answer(self, caller) -> None:
        """Deterministic agent: it should reach for the ranked list rather than repeat
        the closing question."""
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")
        await caller.says("Parachute 500 ml ka 12 piece bhej do")
        await caller.declines_the_suggestions()

        turn = await caller.says("aur kya chal raha hai market me")

        assert "get_recommendations" in [r.name for r in turn.tool_results], (
            f"it answered with {turn.reply_text!r} instead of looking anything up"
        )
