"""The retailer says to put the phone down, and the call is over.

The failure this closes: the retailer said "rakh dijiye call", the agent replied with
a warm goodbye -- and never called ``end_call``. The retailer had gone; the session
still read ACTIVE, with no outcome, so the call sat in the system as live work.

Closing the call is therefore not left to the agent. The agent is told to do it and
usually does; the orchestrator does it anyway. A farewell written by a model is a
sentence, not a state transition, and only one of those two things a reporting system
can count.
"""

from __future__ import annotations

import pytest

from app.domain.enums import CallOutcome, ConversationStatus
from app.domain.exceptions import SessionNotActive

pytestmark = pytest.mark.usefixtures("imported")

RETAILER = "R043"


class TestTheRetailerAsksToHangUp:
    async def test_the_call_ends(self, caller):
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")

        outcome = await caller.says("rakh dijiye call")

        assert outcome.session.status.is_terminal, (
            f"the retailer hung up and the session is still {outcome.session.status}"
        )
        assert outcome.session.outcome is not None
        assert outcome.session.ended_at is not None

    async def test_a_call_with_no_order_ends_as_a_refusal(self, caller):
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")
        outcome = await caller.says("rakh dijiye call")

        assert outcome.session.outcome is CallOutcome.NO_ORDER_REFUSED
        assert outcome.session.status is ConversationStatus.COMPLETED
        draft = await caller.order()
        assert draft is None or not draft.lines

    async def test_they_still_get_a_goodbye(self, caller):
        """Ending the call is not the same as cutting the retailer off mid-sentence.
        The agent's closing line is said, and then the call ends."""
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")
        outcome = await caller.says("rakh dijiye call")

        assert outcome.reply_text, "the retailer was hung up on without a word"

    async def test_nothing_more_can_be_said_on_a_call_that_has_ended(self, caller):
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")
        await caller.says("rakh dijiye call")

        with pytest.raises(SessionNotActive):
            await caller.says("ek minute ruko")

    async def test_an_unconfirmed_basket_is_abandoned_not_refused(self, caller):
        """They were part-way through an order and hung up. That is not a refusal --
        they wanted the goods -- and recording it as one would tell the sales team the
        wrong thing about this retailer."""
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")
        await caller.says("Parachute 500 ml ka 12 piece bhej do")
        draft = await caller.order()
        assert draft is not None and draft.lines, "no basket to abandon"

        outcome = await caller.says("abhi call rakhta hoon")

        assert outcome.session.outcome is CallOutcome.ABANDONED
        assert outcome.session.status is ConversationStatus.CANCELLED


class TestWhatIsNotAHangUp:
    async def test_asking_to_be_called_later_does_not_end_the_call_as_a_refusal(
        self, caller
    ):
        """A callback is its own ending and records its own outcome. The backstop must
        not overwrite it with "they refused"."""
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")
        outcome = await caller.says("abhi busy hoon, shaam ko call karna")

        assert outcome.session.outcome is not CallOutcome.NO_ORDER_REFUSED


class TestTheWrongNumber:
    """Nobody is on the line. The agent apologised politely and left the session
    IDENTIFYING -- a call still being worked, with no retailer in it. Closed in code
    for the same reason as a hang-up: a polite sentence is not a state transition."""

    async def test_the_call_ends_as_a_wrong_retailer(self, caller):
        await caller.start(RETAILER)
        outcome = await caller.says("wrong number")

        assert outcome.session.outcome is CallOutcome.WRONG_RETAILER
        assert outcome.session.status is ConversationStatus.COMPLETED
        assert outcome.session.identity_confirmed is False
        assert outcome.reply_text, "hung up on without an apology"

    async def test_nothing_about_the_account_is_said(self, caller):
        await caller.start(RETAILER)
        await caller.says("wrong number")

        said = caller.transcript_text.lower()
        for private in ("parachute", "saffola", "nihar", "livon", "set wet"):
            assert private not in said, f"disclosed {private!r} to the wrong person"

    async def test_asking_who_is_calling_is_answered_not_hung_up_on(self, caller):
        """It shares an intent with "wrong number" and means something else
        entirely: the person wants to know who we are."""
        await caller.start(RETAILER)
        outcome = await caller.says("kaun bol raha hai")

        assert outcome.session.outcome is not CallOutcome.WRONG_RETAILER
        assert outcome.reply_text
