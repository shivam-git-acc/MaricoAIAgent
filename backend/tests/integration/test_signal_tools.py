"""The agent declaring what it did and what it heard.

These two tools replace the orchestrator reading sentences with regular expressions.
The old arrangement matched patterns against text -- including text the agent had just
written itself -- to recover facts the agent already knew. That cannot work across ten
languages, and it grew a pattern for every new phrasing.

Neither tool decides anything. They record; code still works out the consequences.
"""

from __future__ import annotations

import pytest

from app.infrastructure.mcp.client import InProcessToolAdapter
from app.infrastructure.mcp.tool_registry import ToolContext

from tests.integration.test_mcp_tools import call

pytestmark = pytest.mark.usefixtures("imported")


@pytest.fixture
async def context(services, call_session_factory):
    call = await call_session_factory(session_id="sess_signals")
    return ToolContext(services=services, session=call)


@pytest.fixture
def adapter(context):
    return InProcessToolAdapter(context)


class TestDeclaringAnOffer:
    async def test_asking_for_the_order_records_an_offer(self, adapter, context):
        result = await call(
            adapter, "offer_product", sku_id="P001", asked_for_the_order=True
        )

        assert result.data["recorded"] is True
        assert result.data["awaiting_their_answer"] is True
        assert result.data["display_name"]
        assert "P001" in context.session.open_offers

    async def test_merely_mentioning_it_does_not(self, adapter, context):
        """"Parachute ka stock kaisa chal raha hai?" names a product and offers
        nothing. A "nahi" after it is not a decision about Parachute."""
        result = await call(
            adapter, "offer_product", sku_id="P001", asked_for_the_order=False
        )

        assert result.data["recorded"] is True
        assert result.data["awaiting_their_answer"] is False
        assert "P001" not in context.session.open_offers

    async def test_an_invented_sku_is_refused(self, adapter):
        """The same rule as check_inventory. Recording a code that does not exist
        would quietly poison the call's memory with a product nobody can order."""
        result = await call(
            adapter, "offer_product", sku_id="SKU_SET_WET_GEL_250",
            asked_for_the_order=True,
        )

        assert result.data["recorded"] is False
        assert result.data["reason_code"] == "UNKNOWN_SKU"
        assert "search_products" in result.data["next_step"]


class TestReportingWhatTheRetailerSaid:
    async def test_a_signal_is_recorded_for_the_orchestrator(self, adapter, context):
        await call(
            adapter, "note_retailer_signal",
            has_stock_already=True,
            about_sku_ids=["P001", "P017"],
            evidence="ellam stock irukku",
        )

        assert context.retailer_signal["has_stock_already"] is True
        assert context.retailer_signal["about_sku_ids"] == ["P001", "P017"]

    async def test_it_works_in_a_language_no_pattern_covers(self, adapter, context):
        """The point of the whole change. Tamil is 15 of the 100 retailers and not one
        regular expression in the codebase matches a character of it."""
        await call(
            adapter, "note_retailer_signal",
            wants_to_end_call=True,
            evidence="நான் போனை வைக்கிறேன்",
        )

        assert context.retailer_signal["wants_to_end_call"] is True

    async def test_two_reports_in_one_turn_are_merged(self, adapter, context):
        """A flag once set stays set: the agent does not un-hear something."""
        await call(adapter, "note_retailer_signal", has_stock_already=True)
        await call(adapter, "note_retailer_signal", wants_to_end_call=True)

        assert context.retailer_signal["has_stock_already"] is True
        assert context.retailer_signal["wants_to_end_call"] is True
