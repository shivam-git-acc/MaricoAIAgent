"""What the call has already asked, and the retailer has already refused.

The agent sees a bounded window of recent messages -- fourteen. On a short call that
is the whole conversation; on a long one the sentence in which a retailer said "nahi,
Oats nahi chahiye" scrolls out of view while the decision it expressed still stands.
An agent reading only that window will offer the Oats again, and again, and sound like
it has not been listening.

The fix is not a bigger window. It is to stop asking the agent to remember: the
refusal is recorded against the SKU on the session, and the product is filtered out of
the ranked list before the agent is given it. Nothing it cannot see can be suggested,
however long the call runs -- and the context gets smaller rather than larger, which
is the opposite of what re-sending more history would cost.
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.usefixtures("imported")

RETAILER = "R043"                # Sai Kirana Store, Delhi, D005
PARACHUTE_500 = "P001"


class _NoLines:
    lines: tuple = ()


_NO_LINES = _NoLines()


async def offered_product(caller) -> str | None:
    """The product the agent's last line put on the table, if any."""
    session = await caller.session()
    return session.open_offers[0] if session.open_offers else None


class TestARefusalIsRememberedAgainstTheProduct:
    async def test_the_offer_is_recorded_when_it_is_made(self, caller):
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")
        await caller.says("Parachute 500 ml ka 12 piece bhej do")

        session = await caller.session()
        assert session.offered_skus, "the agent suggested something and it was noted"

    async def test_no_thanks_closes_the_offer(self, caller):
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")
        await caller.says("Parachute 500 ml ka 12 piece bhej do")
        suggested = await offered_product(caller)
        assert suggested is not None

        await caller.says("nahi, bas itna hi")

        session = await caller.session()
        assert suggested in session.declined_skus
        # Closed, not merely noted. Any offer still open is the assortment attempt the
        # refusal itself triggered -- a different product, awaiting its own answer.
        assert suggested not in session.open_offers

    async def test_a_declined_product_is_never_suggested_again(self, caller):
        """Not "is discouraged from being": it is removed from the ranked list the
        agent is given, so there is nothing left to suggest."""
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")
        await caller.says("Parachute 500 ml ka 12 piece bhej do")
        refused = await offered_product(caller)
        await caller.says("nahi, bas itna hi")

        later = await caller.says("aur kya chal raha hai aajkal")
        assert refused not in (later.reply_text or "")
        assert refused not in [
            line.sku_id for line in ((await caller.order()) or _NO_LINES).lines
        ]

    async def test_the_refusal_outlives_the_message_window(self, caller):
        """The point of holding this on the session. Twenty turns later the words are
        long gone from the window; the decision is not."""
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")
        await caller.says("Parachute 500 ml ka 12 piece bhej do")
        refused = await offered_product(caller)
        await caller.says("nahi, bas itna hi")

        for _ in range(16):
            await caller.says("market kaisa hai")

        session = await caller.session()
        assert refused in session.declined_skus
        assert refused not in (caller.last.reply_text or "")


class TestTheSameProductIsNotOfferedTwice:
    async def test_a_second_line_does_not_repeat_the_first_suggestion(self, caller):
        """Two products added, two different suggestions -- or none, but never the
        same one twice."""
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")
        first = await caller.says("Parachute 500 ml ka 12 piece bhej do")
        second = await caller.says("Parachute 200 ml ka 6 piece bhi bhej do")

        session = await caller.session()
        assert len(session.offered_skus) == len(set(session.offered_skus)), (
            f"a product was offered twice: {session.offered_skus}"
        )
        assert first.reply_text != second.reply_text


class TestARetailerWhoSaysTheyAreStocked:
    """The failure this closes: the agent asked about two products, the retailer said
    "already in stock hai sab cheeze", and the next line told them their stock of one
    of those two must be running low. The system knows when they last *bought* from
    the distributor; only the retailer can see the shelf. Their answer wins."""

    async def test_it_declines_everything_the_last_line_put_on_the_table(self, caller):
        await caller.start(RETAILER)
        opening = await caller.says("haan main hi bol raha hoon")

        session = await caller.session()
        raised = list(session.offered_skus)

        await caller.says("already in stock hai sab cheeze")

        session = await caller.session()
        declined = set(session.declined_skus)
        assert declined, (
            "the retailer said they are stocked and nothing was recorded as refused; "
            f"the opening line was {opening.reply_text!r}"
        )
        assert session.open_offers == []
        if raised:
            assert declined.issuperset(raised)

    async def test_it_does_not_ask_about_those_products_again(self, caller):
        await caller.start(RETAILER)
        await caller.says("haan main hi bol raha hoon")
        await caller.says("already in stock hai sab cheeze")

        session = await caller.session()
        gone = set(session.declined_skus)

        later = await caller.says("market theek chal raha hai")
        context = await caller.context()
        assert gone.isdisjoint(
            {item["sku_id"] for item in context.agent_context.recommendations}
        ), "a product they called stocked was still in the ranked list"
        assert later.reply_text is not None
