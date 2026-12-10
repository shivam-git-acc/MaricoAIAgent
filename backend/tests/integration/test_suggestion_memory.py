"""A refusal that outlives the call it was given in.

Within one call, a product the retailer turned down is struck from the ranked list and
cannot come round again. That was never the hard part. The hard part is the *next* call:
an agent whose memory resets at hangup asks the same shopkeeper about the same oats
every week, and nothing makes an automated caller feel automated faster.

So offers and refusals are written against the retailer, not the session, and a refusal
rests for a period that lengthens each time it is repeated -- 21 days, then 60, then
150. One no is a circumstance; three is a preference.
"""

from __future__ import annotations

import datetime as dt

import pytest

from app.application.orchestration.context_builder import ContextBuilder

pytestmark = pytest.mark.anyio

TODAY = dt.date(2026, 11, 20)
LIVON = "P013"
OATS = "P011"


@pytest.fixture
def memory(services):
    return services.suggestion_memory


class TestWhatTheRepositoryRemembers:
    async def test_an_offer_on_its_own_suppresses_nothing(self, memory) -> None:
        """Being asked is not refusing. A product offered and bought, or offered and
        left unanswered, must come back round next call."""
        await memory.record_offered("R043", [LIVON], on=TODAY, session_id="s1")

        assert await memory.suppressed("R043", as_of=TODAY) == {}

    async def test_a_refusal_rests_for_three_weeks(self, memory) -> None:
        await memory.record_declined("R043", [LIVON], on=TODAY, session_id="s1")

        resting = await memory.suppressed("R043", as_of=TODAY)
        assert resting == {LIVON: 21}

    async def test_it_comes_back_once_the_period_is_over(self, memory) -> None:
        await memory.record_declined("R043", [LIVON], on=TODAY, session_id="s1")

        assert await memory.suppressed(
            "R043", as_of=TODAY + dt.timedelta(days=21)
        ) == {}

    async def test_a_second_refusal_rests_far_longer(self, memory) -> None:
        """And the count is what lengthens it, so the two calls must accumulate rather
        than overwrite -- which is why the write is an upsert."""
        await memory.record_declined("R043", [LIVON], on=TODAY, session_id="s1")
        later = TODAY + dt.timedelta(days=30)
        await memory.record_declined("R043", [LIVON], on=later, session_id="s2")

        assert await memory.suppressed("R043", as_of=later) == {LIVON: 60}

    async def test_each_retailer_is_remembered_separately(self, memory) -> None:
        await memory.record_declined("R043", [LIVON], on=TODAY, session_id="s1")

        assert await memory.suppressed("R079", as_of=TODAY) == {}

    async def test_several_products_in_one_write(self, memory) -> None:
        await memory.record_declined("R043", [LIVON, OATS], on=TODAY, session_id="s1")

        assert set(await memory.suppressed("R043", as_of=TODAY)) == {LIVON, OATS}

    async def test_an_offer_after_a_refusal_does_not_clear_it(self, memory) -> None:
        """The two counters are independent on purpose: offering a resting product by
        hand, or on a later eligible call, must not reset the refusal history."""
        await memory.record_declined("R043", [LIVON], on=TODAY, session_id="s1")
        await memory.record_offered("R043", [LIVON], on=TODAY, session_id="s1")

        assert await memory.suppressed("R043", as_of=TODAY) == {LIVON: 21}

    async def test_writing_nothing_is_not_an_error(self, memory) -> None:
        """Called on every turn, usually with an empty list."""
        await memory.record_declined("R043", [], on=TODAY, session_id="s1")
        await memory.record_offered("R043", [], on=TODAY, session_id="s1")

        assert await memory.suppressed("R043", as_of=TODAY) == {}


class TestWhatTheNextCallSees:
    """The read path. A refusal nobody reads back is just a row in a table."""

    async def test_a_resting_product_is_not_in_the_ranked_list(
        self, services, call_session_factory
    ) -> None:
        session = await call_session_factory(session_id="sess_before")
        before = await ContextBuilder(services).build(session)
        offered = {item["sku_id"] for item in before.agent_context.recommendations}
        assert offered, "the retailer has recommendations to begin with"
        victim = sorted(offered)[0]

        await services.suggestion_memory.record_declined(
            "R043", [victim], on=TODAY, session_id="sess_before"
        )

        later = await call_session_factory(session_id="sess_after")
        after = await ContextBuilder(services).build(later)
        assert victim not in {
            item["sku_id"] for item in after.agent_context.recommendations
        }

    async def test_the_reason_is_reported_rather_than_left_as_a_gap(
        self, services, call_session_factory
    ) -> None:
        """A recommendation that silently disappears looks like a bug to whoever is
        reading the console, so the wait comes back with the suppression."""
        session = await call_session_factory(session_id="sess_before")
        before = await ContextBuilder(services).build(session)
        victim = sorted(
            item["sku_id"] for item in before.agent_context.recommendations
        )[0]
        await services.suggestion_memory.record_declined(
            "R043", [victim], on=TODAY, session_id="sess_before"
        )

        later = await call_session_factory(session_id="sess_after")
        after = await ContextBuilder(services).build(later)

        assert after.resting_suggestions == {victim: 21}

    async def test_the_agent_is_never_told_what_was_withheld(
        self, services, call_session_factory
    ) -> None:
        """A model that can see a suppressed product is a model that can mention it,
        so the explanation goes to the operator's console and not into the briefing."""
        session = await call_session_factory(session_id="sess_before")
        before = await ContextBuilder(services).build(session)
        victim = sorted(
            item["sku_id"] for item in before.agent_context.recommendations
        )[0]
        await services.suggestion_memory.record_declined(
            "R043", [victim], on=TODAY, session_id="sess_before"
        )

        later = await call_session_factory(session_id="sess_after")
        after = await ContextBuilder(services).build(later)

        assert victim not in repr(after.agent_context.turn_hints)
        assert victim not in repr(after.agent_context.recommendations)

    async def test_a_product_they_bought_is_still_recommended_next_call(
        self, services, call_session_factory
    ) -> None:
        """The negative control. Only refusals rest; an ordinary offer does not cost
        the retailer a product they might want again."""
        session = await call_session_factory(session_id="sess_before")
        before = await ContextBuilder(services).build(session)
        ranked = sorted(item["sku_id"] for item in before.agent_context.recommendations)
        await services.suggestion_memory.record_offered(
            "R043", ranked, on=TODAY, session_id="sess_before"
        )

        later = await call_session_factory(session_id="sess_after")
        after = await ContextBuilder(services).build(later)

        assert sorted(
            item["sku_id"] for item in after.agent_context.recommendations
        ) == ranked


class TestWhatTheConsoleShows:
    """The same suppression, visible to the operator rather than only to the code."""

    async def test_the_panel_does_not_list_what_the_agent_will_not_pitch(
        self, client, services
    ) -> None:
        before = (await client.get("/api/v1/retailers/R043/recommendations")).json()
        victim = before["recommendations"][0]["sku_id"]
        await services.suggestion_memory.record_declined(
            "R043", [victim], on=TODAY, session_id="s1"
        )

        after = (await client.get("/api/v1/retailers/R043/recommendations")).json()

        assert victim not in {item["sku_id"] for item in after["recommendations"]}

    async def test_the_absence_is_explained_rather_than_left_blank(
        self, client, services
    ) -> None:
        before = (await client.get("/api/v1/retailers/R043/recommendations")).json()
        victim = before["recommendations"][0]["sku_id"]
        await services.suggestion_memory.record_declined(
            "R043", [victim], on=TODAY, session_id="s1"
        )

        body = (await client.get("/api/v1/retailers/R043/recommendations")).json()

        assert body["resting"] == [
            {
                "sku_id": victim,
                "product_name": body["resting"][0]["product_name"],
                "days_until_eligible": 21,
            }
        ]
        assert body["resting"][0]["product_name"] != victim, "named, not just coded"

    async def test_nothing_resting_is_an_empty_list_not_a_missing_field(
        self, client
    ) -> None:
        body = (await client.get("/api/v1/retailers/R079/recommendations")).json()
        assert body["resting"] == []
