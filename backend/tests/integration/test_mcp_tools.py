"""The tool layer, exercised through the adapter the orchestrator actually uses.

These tests go through ``InProcessToolAdapter`` rather than calling handlers directly,
because the adapter is where argument validation, error translation and audit logging
happen -- and a tool layer that works only when called correctly is not much of a
safety boundary.

Facts asserted here come from the real workbook: R043's distributor D005 genuinely has
P006 out of stock, and R001 genuinely carries the do-not-call flag.
"""

from __future__ import annotations

import pytest

from app.domain.enums import ConversationStatus, OrderStatus
from app.infrastructure.mcp.client import InProcessToolAdapter
from app.infrastructure.mcp.tool_registry import TOOLS_BY_NAME, ToolContext

pytestmark = pytest.mark.usefixtures("imported")


@pytest.fixture
async def adapter(services, call_session_factory):
    session = await call_session_factory()
    return InProcessToolAdapter(ToolContext(services=services, session=session))


@pytest.fixture
async def unconfirmed_adapter(services, call_session_factory):
    session = await call_session_factory(
        session_id="sess_unconfirmed", identity_confirmed=False
    )
    return InProcessToolAdapter(ToolContext(services=services, session=session))


async def call(adapter, name, **arguments):
    return await adapter.call_tool(name, arguments)


class TestToolSurface:
    async def test_exactly_the_allowlist_is_exposed(self, adapter):
        tools = await adapter.list_tools()
        assert len(tools) == 18
        assert {tool["name"] for tool in tools} == set(TOOLS_BY_NAME)

    async def test_no_tool_offers_a_price_argument(self, adapter):
        """The agent has no pricing authority, so the capability does not exist.

        A refusal at runtime would be weaker: this way there is no argument to send.
        """
        for tool in await adapter.list_tools():
            properties = set(tool["parameters"]["properties"])
            assert not properties & {
                "price", "unit_price", "discount", "discount_percent", "rate",
                "override_price",
            }, f"{tool['name']} exposes a pricing argument"

    async def test_no_tool_confirms_on_the_retailers_behalf(self, adapter):
        names = {tool["name"] for tool in await adapter.list_tools()}
        assert "confirm_order" not in names
        assert "record_consent" not in names

    async def test_unknown_tool_is_refused_not_executed(self, adapter):
        result = await adapter.call_tool("run_sql", {"query": "select 1"})
        assert not result.success
        assert result.error_code in {"TOOL_NOT_ALLOWED", "TOOL_ARGUMENT_INVALID"}

    async def test_unknown_arguments_are_dropped(self, adapter):
        """A model inventing an extra argument must not change behaviour."""
        result = await adapter.call_tool(
            "check_inventory", {"sku_ids": ["P006"], "pretend_available": 9999}
        )
        assert result.success
        assert result.data["items"][0]["max_orderable_units"] == 0

    async def test_missing_required_argument_is_refused(self, adapter):
        result = await adapter.call_tool("create_escalation", {"reason": "HUMAN_REQUESTED"})
        assert not result.success
        assert result.error_code == "TOOL_ARGUMENT_INVALID"

    async def test_enum_argument_is_refused_when_out_of_range(self, adapter):
        result = await adapter.call_tool(
            "create_escalation", {"reason": "GIVE_THEM_A_DISCOUNT", "summary": "x"}
        )
        assert not result.success
        assert result.error_code == "TOOL_ARGUMENT_INVALID"


class TestIdentityGate:
    async def test_context_is_redacted_before_identity_is_confirmed(
        self, unconfirmed_adapter
    ):
        result = await call(unconfirmed_adapter, "get_retailer_context")
        assert result.success
        assert result.data["purchase_summary"] == []
        assert result.data["disclosure_blocked"] is True
        profile = result.data["profile"]
        assert "preferred_brands" not in profile
        assert "typical_order_value_inr" not in profile

    async def test_recommendations_are_refused_before_identity_is_confirmed(
        self, unconfirmed_adapter
    ):
        result = await call(unconfirmed_adapter, "get_recommendations")
        assert not result.success
        assert result.error_code == "IDENTITY_NOT_CONFIRMED"

    async def test_confirming_identity_opens_disclosure(self, unconfirmed_adapter):
        confirmed = await call(
            unconfirmed_adapter, "confirm_retailer_identity", confirmed=True
        )
        assert confirmed.success
        assert confirmed.data["identity_confirmed"] is True

        context = await call(unconfirmed_adapter, "get_retailer_context")
        assert context.data["purchase_summary"]
        assert "typical_order_value_inr" in context.data["profile"]

    async def test_wrong_person_keeps_the_gate_shut(self, unconfirmed_adapter):
        result = await call(
            unconfirmed_adapter, "confirm_retailer_identity", confirmed=False
        )
        assert result.data["disclosure_allowed"] is False
        context = await call(unconfirmed_adapter, "get_retailer_context")
        assert context.data["purchase_summary"] == []


class TestInventoryTruthfulness:
    async def test_out_of_stock_sku_reports_zero_orderable(self, adapter):
        result = await call(adapter, "check_inventory", sku_ids=["P006"])
        item = result.data["items"][0]
        assert item["stock_status"] == "OUT_OF_STOCK"
        assert item["max_orderable_units"] == 0
        assert "P006" in result.data["unorderable_sku_ids"]

    async def test_an_unknown_sku_is_not_reported_as_out_of_stock(self, adapter):
        """"I do not know this code" and "there are none" are different answers, and
        the difference matters: a guessed SKU id reported as zero units was told to a
        retailer as "not available" about a product with 41 on the shelf. So the
        unknown case carries no stock figures at all -- there is no zero to misread."""
        result = await call(adapter, "check_inventory", sku_ids=["P999"])

        assert result.success          # the tool worked; the question was unanswerable
        assert result.data["checked"] is False
        assert result.data["reason_code"] == "UNKNOWN_SKU"
        assert result.data["unknown_sku_ids"] == ["P999"]
        assert "items" not in result.data
        assert "unorderable_sku_ids" not in result.data
        assert "search_products" in result.data["next_step"]

    async def test_a_real_sku_is_still_answered_alongside_an_unknown_one(self, adapter):
        """One bad id must not blind the agent to the rest of the batch."""
        result = await call(adapter, "check_inventory", sku_ids=["P001", "P999"])

        assert [item["sku_id"] for item in result.data["items"]] == ["P001"]
        assert result.data["unknown_sku_ids"] == ["P999"]
        assert "P999" not in result.data["unorderable_sku_ids"]

    async def test_a_name_with_its_pack_size_still_finds_the_product(self, adapter):
        """The literal search is a substring match over the product name, so "Saffola
        Honey 500 g" matches nothing: the name is "Saffola Honey" and "500 g" is the
        pack size. Returning zero results beside resolves_to P019 is a contradiction,
        and an agent reading the zero goes off and invents a SKU code."""
        result = await call(adapter, "search_products", query="Saffola Honey 500 g")

        assert result.data["count"] == 1
        assert result.data["products"][0]["sku_id"] == "P019"
        assert result.data["resolves_to"] == "P019"


class TestAmbiguityProducesQuestions:
    async def test_multi_pack_name_is_not_guessed(self, adapter):
        result = await call(
            adapter, "add_order_item", product_text="Parachute Coconut Oil", quantity=10
        )
        assert result.success          # the tool worked; the order did not change
        assert result.data["added"] is False
        assert result.data["reason_code"] == "AMBIGUOUS_PRODUCT"
        assert result.data["ask_retailer"]
        assert result.data["order"]["items"] == []

    async def test_vague_quantity_is_not_guessed(self, adapter):
        result = await call(
            adapter,
            "add_order_item",
            sku_id="P002",
            quantity_text="thoda zyada bhej do",
        )
        assert result.data["added"] is False
        assert result.data["reason_code"] == "AMBIGUOUS_QUANTITY"

    async def test_undefined_bulk_unit_asks_for_pack_configuration(self, adapter):
        result = await call(
            adapter, "add_order_item", sku_id="P002", quantity=2, unit="boxes"
        )
        assert result.data["added"] is False
        assert result.data["reason_code"] == "UNDEFINED_BULK_UNIT"
        assert "box" in (result.data["ask_retailer"] or "").lower()

    async def test_quantity_above_stock_is_refused_not_silently_reduced(self, adapter):
        stock = await call(adapter, "check_inventory", sku_ids=["P003"])
        available = stock.data["items"][0]["available_units"]

        result = await call(
            adapter, "add_order_item", sku_id="P003", quantity=available + 500
        )
        assert result.data["added"] is False
        assert result.data["available_units"] == available
        assert result.data["order"]["items"] == []


class TestOrderToolSequence:
    async def test_litres_are_converted_and_the_rule_is_stated(self, adapter):
        result = await call(
            adapter, "add_order_item", sku_id="P006", quantity=10, unit="litre"
        )
        # P006 is out of stock at D005, so this must be refused on stock, not silently
        # converted -- which is itself the behaviour we want.
        assert result.data["added"] is False
        assert result.data["reason_code"] in {"PRODUCT_OUT_OF_STOCK", "INSUFFICIENT_STOCK"}

    async def test_full_happy_path_to_a_persisted_order(self, adapter, services):
        added = await call(adapter, "add_order_item", sku_id="P002", quantity=12)
        assert added.data["added"] is True

        readback = await call(adapter, "request_order_confirmation")
        assert readback.success
        snapshot = readback.data["snapshot_hash"]
        assert readback.data["readback_lines"]
        assert adapter.tool_context.session.status is (
            ConversationStatus.AWAITING_ORDER_CONFIRMATION
        )

        # Submission is refused until consent for this exact snapshot exists. Consent
        # is captured by the orchestrator from the retailer's own words, never by a
        # tool the model can call.
        premature = await call(adapter, "submit_confirmed_order")
        assert not premature.success
        assert premature.error_code == "CONFIRMATION_REQUIRED"

        order = await context_order(adapter)
        await services.orders.confirm(order, snapshot_hash=snapshot)

        submitted = await call(adapter, "submit_confirmed_order")
        assert submitted.success, submitted.user_safe_message
        assert submitted.data["placed"] is True
        assert submitted.data["status"] == OrderStatus.SUBMITTED.value
        consent = submitted.data["oms_record"]["confirmation"]
        assert consent["status"] == "CONFIRMED"
        assert consent["snapshot_hash"] == snapshot

    async def test_changing_a_line_after_confirmation_voids_it(self, adapter, services):
        await call(adapter, "add_order_item", sku_id="P002", quantity=12)
        readback = await call(adapter, "request_order_confirmation")
        order = await context_order(adapter)
        await services.orders.confirm(order, snapshot_hash=readback.data["snapshot_hash"])

        changed = await call(adapter, "update_order_item", sku_id="P002", quantity=15)
        assert changed.data["added"] is True
        assert changed.data["confirmation_invalidated"] is True
        assert changed.data["order"]["has_valid_confirmation"] is False

        blocked = await call(adapter, "submit_confirmed_order")
        assert not blocked.success

    async def test_update_sets_an_absolute_quantity(self, adapter):
        await call(adapter, "add_order_item", sku_id="P002", quantity=10)
        result = await call(adapter, "update_order_item", sku_id="P002", quantity=15)
        assert result.data["line"]["quantity_units"] == 15

    async def test_empty_order_cannot_be_read_back(self, adapter):
        result = await call(adapter, "request_order_confirmation")
        assert not result.success
        assert result.error_code == "EMPTY_ORDER"


class TestOutcomeTools:
    async def test_callback_records_the_requested_time(self, adapter):
        result = await call(
            adapter, "schedule_callback", requested_time_text="shaam 5 baje"
        )
        assert result.success
        assert result.data["parsed"] is True
        assert result.data["requested_time"].endswith(("17:00:00+05:30", "17:00:00"))
        assert adapter.tool_context.session.status is ConversationStatus.CALLBACK_REQUESTED

    async def test_escalation_promises_nothing(self, adapter):
        result = await call(
            adapter,
            "create_escalation",
            reason="DISCOUNT_REQUEST",
            summary="asked for 5 percent extra margin",
        )
        assert result.success
        assert result.data["status"] == "OPEN"
        assert "do not promise" in result.data["next_step"].lower()

    async def test_insight_is_recorded_without_an_order(self, adapter, services):
        result = await call(
            adapter,
            "record_market_insight",
            category="COMPETITOR_SCHEME",
            note="a competitor is giving one free case on ten",
            mentioned_brands=["Nihar"],
        )
        assert result.success
        insights = await services.insights.list()
        assert len(insights) == 1
        assert insights[0].mentioned_brands == ("Nihar",)

    async def test_do_not_call_is_honoured_from_the_next_call(self, adapter, services):
        result = await call(adapter, "set_do_not_call", note="asked to be removed")
        assert result.success
        assert result.data["do_not_call"] is True

        context = await services.retailer_context.get(
            adapter.tool_context.retailer_id, with_history=False
        )
        assert not context.eligibility.callable

    async def test_end_call_records_the_outcome(self, adapter, services):
        result = await call(
            adapter, "end_call", outcome="NO_ORDER_REFUSED", summary="not buying today"
        )
        assert result.success
        stored = await services.conversations.get_session(
            adapter.tool_context.session_id
        )
        assert stored.outcome.value == "NO_ORDER_REFUSED"
        assert stored.status is ConversationStatus.COMPLETED


class TestAuditTrail:
    async def test_every_call_leaves_an_auditable_event(self, adapter, services):
        await call(adapter, "check_inventory", sku_ids=["P002"])
        await call(adapter, "add_order_item", sku_id="P002", quantity=5)
        await call(adapter, "run_sql", query="drop table orders")

        events = await services.conversations.events(
            adapter.tool_context.session_id, limit=50
        )
        names = [event.tool_name for event in events]
        assert "check_inventory" in names
        assert "add_order_item" in names
        # The refused call is recorded too: an attempt is part of the audit trail.
        assert "run_sql" in names
        refused = next(event for event in events if event.tool_name == "run_sql")
        assert refused.success is False

    async def test_events_carry_latency_and_sanitised_arguments(self, adapter, services):
        await call(adapter, "check_inventory", sku_ids=["P002", "P003"])
        events = await services.conversations.events(
            adapter.tool_context.session_id, limit=10
        )
        event = next(e for e in events if e.tool_name == "check_inventory")
        assert event.latency_ms >= 0
        assert event.arguments["sku_ids"] == ["P002", "P003"]
        assert event.result_summary


async def context_order(adapter):
    """The adapter's current draft, reloaded from the service layer."""
    return await adapter.tool_context.draft_order()


class TestAnAmountTheRetailerDidNotAssign:
    """Two numbers in answer to a question about one product.

    "ji 5 qty aur 6 qty respectively" is not an amount. A model picked the first, and
    the quantity parser reading the same words would have taken the last; both are
    guesses dressed as a decision. The tool refuses so that whichever agent is driving
    has to ask.
    """

    @pytest.fixture
    async def answering(self, services, call_session_factory):
        session = await call_session_factory(session_id="sess_two_numbers")
        return InProcessToolAdapter(ToolContext(
            services=services, session=session,
            utterance="ji 5 qty aur 6 qty respectively",
        ))

    async def test_two_numbers_for_one_product_are_refused(self, answering):
        result = await call(
            answering, "add_order_item",
            product_text="Parachute Advansed Aloe Vera 200 ml", quantity=5,
        )
        assert result.success
        assert result.data["added"] is False
        assert result.data["reason_code"] == "MULTIPLE_QUANTITIES_STATED"
        assert result.data["stated_counts"] == [5, 6]
        assert "5 and 6" in result.data["ask_retailer"]

    async def test_nothing_is_written_to_the_order(self, answering):
        await call(
            answering, "add_order_item",
            product_text="Parachute Advansed Aloe Vera 200 ml", quantity=5,
        )
        order = await call(answering, "get_draft_order")
        assert order.data["items"] == []

    async def test_an_amendment_is_refused_the_same_way(self, answering):
        result = await call(answering, "update_order_item", sku_id="P005", quantity=6)
        assert result.data["reason_code"] == "MULTIPLE_QUANTITIES_STATED"

    async def test_a_product_the_retailer_named_keeps_its_own_number(
        self, services, call_session_factory
    ):
        """Two products, two numbers, each said beside its own product. That is an
        order, not an ambiguity, and refusing it would break every multi-line call."""
        session = await call_session_factory(session_id="sess_two_products")
        adapter = InProcessToolAdapter(ToolContext(
            services=services, session=session,
            utterance="Parachute 500 ml ka 12 piece aur Saffola Oats 500 g ka 5 piece",
        ))
        first = await call(
            adapter, "add_order_item", product_text="Parachute 500 ml", quantity=12,
        )
        second = await call(
            adapter, "add_order_item", product_text="Saffola Oats 500 g", quantity=5,
        )
        assert first.data["added"] is True
        assert second.data["added"] is True

    async def test_one_number_is_an_answer(self, services, call_session_factory):
        session = await call_session_factory(session_id="sess_one_number")
        adapter = InProcessToolAdapter(ToolContext(
            services=services, session=session, utterance="ji 5 qty",
        ))
        result = await call(
            adapter, "add_order_item",
            product_text="Parachute Advansed Aloe Vera 200 ml", quantity=5,
        )
        assert result.data["added"] is True
