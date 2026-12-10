"""The HTTP surface, against the real database and the deterministic agent.

Exercised through the real app with its dependency graph overridden only at the
database and agent boundaries, so the error mapping, the Pydantic request models and
the routers are all under test. The negative cases matter more than the happy ones:
this is the layer a frontend can reach, so it is the layer where a missing guard turns
into an order nobody placed.
"""

from __future__ import annotations

import pytest
from httpx import ASGITransport, AsyncClient

from app.api import deps
from app.main import create_app

pytestmark = pytest.mark.usefixtures("imported")

DNC_RETAILER = "R001"
RETAILER = "R043"
PARACHUTE_500 = "P001"
SAFFOLA_GOLD_1L = "P006"          # out of stock at D005
PARACHUTE_1L = "P003"             # 13 units at D005


@pytest.fixture
async def client(session, services, frozen_clock):
    """The real app, with this test's transaction and a key-free agent."""
    from app.infrastructure.agents.mock_agent import MockAgent

    app = create_app()
    agent = MockAgent()
    app.dependency_overrides[deps.get_session] = lambda: session
    app.dependency_overrides[deps.get_services] = lambda: services
    app.dependency_overrides[deps.get_agent] = lambda: agent

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as http:
        yield http


async def open_call(client, retailer_id: str = RETAILER) -> str:
    response = await client.post("/api/v1/sessions", json={"retailer_id": retailer_id})
    assert response.status_code == 201, response.text
    return response.json()["session"]["session_id"]


async def say(client, session_id: str, text: str):
    response = await client.post(
        f"/api/v1/sessions/{session_id}/messages", json={"text": text}
    )
    assert response.status_code == 200, response.text
    return response.json()


class TestRetailers:
    async def test_list_returns_the_hundred_retailers_with_dnc_visible(self, client):
        response = await client.get("/api/v1/retailers?limit=200")
        assert response.status_code == 200
        body = response.json()
        assert body["total"] == 100
        flagged = [item for item in body["items"] if item["do_not_call"]]
        assert {item["retailer_id"] for item in flagged} == {"R001", "R025", "R082"}

    async def test_callable_only_excludes_flagged_retailers(self, client):
        response = await client.get("/api/v1/retailers?callable_only=true&limit=200")
        body = response.json()
        assert body["total"] == 97
        assert not any(item["do_not_call"] for item in body["items"])

    async def test_filters_are_applied_in_the_query_not_the_page(self, client):
        """A filter applied after paging would return short pages and a wrong total."""
        response = await client.get("/api/v1/retailers?language=Hindi&limit=5")
        body = response.json()
        assert body["total"] == 30
        assert len(body["items"]) == 5
        assert all(item["preferred_language"] == "Hindi" for item in body["items"])

    async def test_context_includes_eligibility_and_due_counts(self, client):
        response = await client.get(f"/api/v1/retailers/{RETAILER}/context")
        assert response.status_code == 200
        body = response.json()
        assert body["eligibility"]["callable"] is True
        assert body["purchase_summary"]
        assert body["as_of_date"] == "2026-11-20"
        assert body["call_priority"]

    async def test_a_flagged_retailer_reports_why_it_cannot_be_called(self, client):
        response = await client.get(f"/api/v1/retailers/{DNC_RETAILER}/context")
        body = response.json()
        assert body["eligibility"]["callable"] is False
        assert "not call" in body["eligibility"]["blocking_reason"].lower().replace("_", " ")

    async def test_unknown_retailer_is_a_404_with_a_stable_code(self, client):
        response = await client.get("/api/v1/retailers/R999/context")
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "RETAILER_NOT_FOUND"

    async def test_recommendations_are_typed_and_explained(self, client):
        response = await client.get(f"/api/v1/retailers/{RETAILER}/recommendations")
        assert response.status_code == 200
        body = response.json()
        assert len(body["recommendations"]) <= 3
        for item in body["recommendations"]:
            assert item["type"] in {"REPLENISHMENT", "CROSS_SELL", "TRADE_UP"}
            assert item["reason_codes"]
            assert item["explanation"]


class TestProducts:
    async def test_catalogue_lists_twenty_skus(self, client):
        response = await client.get("/api/v1/products?limit=100")
        assert response.json()["total"] == 20

    async def test_a_product_quotes_both_mrp_and_billing_price(self, client):
        response = await client.get(f"/api/v1/products/{PARACHUTE_500}")
        body = response.json()
        assert body["billing_price_inr"] == "Rs 176"
        assert body["mrp_inr"] != body["billing_price_inr"]

    async def test_inventory_reports_out_of_stock_truthfully(self, client):
        response = await client.get(
            f"/api/v1/distributors/D005/inventory?sku_ids={SAFFOLA_GOLD_1L}"
        )
        item = response.json()["items"][0]
        assert item["stock_status"] == "OUT_OF_STOCK"
        assert item["max_orderable_units"] == 0


class TestSessions:
    async def test_opening_a_call_returns_a_greeting_in_the_retailers_language(
        self, client
    ):
        response = await client.post(
            "/api/v1/sessions", json={"retailer_id": RETAILER, "channel": "VOICE"}
        )
        assert response.status_code == 201
        body = response.json()
        assert body["session"]["preferred_language"] == "Hindi"
        assert body["session"]["identity_confirmed"] is False
        assert body["initial_message"]
        assert "Namaste" in body["initial_message"]

    async def test_a_do_not_call_retailer_cannot_be_called(self, client):
        response = await client.post(
            "/api/v1/sessions", json={"retailer_id": DNC_RETAILER}
        )
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "RETAILER_NOT_CALLABLE"

    async def test_an_override_requires_a_reason_and_is_recorded(self, client):
        """A bypass nobody can account for afterwards is not a control."""
        response = await client.post(
            "/api/v1/sessions",
            json={
                "retailer_id": DNC_RETAILER,
                "override_reason": "product owner testing the DNC path",
            },
        )
        assert response.status_code == 201
        session = response.json()["session"]
        assert session["dnc_override_reason"] == "product owner testing the DNC path"

    async def test_a_turn_returns_session_order_and_trace_together(self, client):
        session_id = await open_call(client)
        await say(client, session_id, "haan main hi bol raha hoon")
        turn = await say(client, session_id, "Parachute 500 ml ka 12 piece bhej do")

        assert turn["message"]["text"]
        assert turn["draft_order"]["items"][0]["sku_id"] == PARACHUTE_500
        assert turn["draft_order"]["items"][0]["quantity_units"] == 12
        assert turn["needs_confirmation"] is False
        assert any(event["tool_name"] == "add_order_item" for event in turn["tool_trace"])

    async def test_the_trace_shows_where_a_claim_came_from(self, client):
        session_id = await open_call(client)
        await say(client, session_id, "haan bol raha hoon")
        await say(client, session_id, "Saffola Gold 1 litre ka 10 piece bhej do")

        response = await client.get(f"/api/v1/sessions/{session_id}/trace")
        events = response.json()["events"]
        assert events
        assert all("latency_ms" in event for event in events)
        assert any("OUT_OF_STOCK" in (event["result_summary"] or "") for event in events)

    async def test_a_transcript_message_has_the_same_shape_as_a_turn_message(self, client):
        """One field name for one thing. The console reads both endpoints into the same
        Message type, so a transcript that said "content" where a turn says "text"
        rendered the whole call as empty bubbles."""
        session_id = await open_call(client)
        turn = await say(client, session_id, "haan ji, Sai Kirana Store se")
        response = await client.get(f"/api/v1/sessions/{session_id}/transcript")
        message = response.json()["messages"][-1]
        assert set(turn["message"]) <= set(message), (
            "a transcript message carries at least the fields a turn message does"
        )
        assert message["text"]

    async def test_transcript_is_returned_in_order(self, client):
        session_id = await open_call(client)
        await say(client, session_id, "haan bol raha hoon")
        await say(client, session_id, "Parachute 500 ml ka 5 piece bhej do")

        messages = (
            await client.get(f"/api/v1/sessions/{session_id}/transcript")
        ).json()["messages"]
        retailer_said = [m["text"] for m in messages if m["speaker"] == "retailer"]
        assert retailer_said[-1] == "Parachute 500 ml ka 5 piece bhej do"

    async def test_a_message_to_an_unknown_session_is_a_404(self, client):
        response = await client.post(
            "/api/v1/sessions/sess_nope/messages", json={"text": "hello"}
        )
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "SESSION_NOT_FOUND"

    async def test_an_unknown_field_is_rejected_rather_than_ignored(self, client):
        """Silently dropping an unexpected field hides frontend bugs."""
        response = await client.post(
            "/api/v1/sessions", json={"retailer_id": RETAILER, "discount": 10}
        )
        assert response.status_code == 422
        assert response.json()["error"]["code"] == "REQUEST_INVALID"


class TestOrderEndpoints:
    async def test_the_full_lifecycle_to_a_persisted_oms_record(self, client):
        session_id = await open_call(client)
        await say(client, session_id, "haan bol raha hoon")
        turn = await say(client, session_id, "Parachute 500 ml ka 12 piece bhej do")
        order_id = turn["draft_order"]["order_id"]

        readback = await client.post(f"/api/v1/orders/{order_id}/readback")
        assert readback.status_code == 200
        snapshot = readback.json()["snapshot_hash"]
        assert readback.json()["readback_lines"]

        # Submitting before consent is refused, not merely discouraged.
        premature = await client.post(f"/api/v1/orders/{order_id}/submit")
        assert premature.status_code == 409
        assert premature.json()["error"]["code"] == "CONFIRMATION_REQUIRED"

        confirmed = await client.post(
            f"/api/v1/orders/{order_id}/confirm",
            json={"retailer_confirmed": True, "snapshot_hash": snapshot},
        )
        assert confirmed.status_code == 200
        assert confirmed.json()["has_valid_confirmation"] is True

        submitted = await client.post(f"/api/v1/orders/{order_id}/submit")
        assert submitted.status_code == 201
        body = submitted.json()
        assert body["status"] == "SUBMITTED"
        assert body["oms_record"]["confirmation"]["snapshot_hash"] == snapshot
        assert body["oms_record"]["order_value_inr"] == 176.0 * 12

    async def test_a_frontend_flag_alone_cannot_confirm_an_order(self, client):
        """The snapshot hash is required, so a console cannot assert consent."""
        session_id = await open_call(client)
        await say(client, session_id, "haan bol raha hoon")
        turn = await say(client, session_id, "Parachute 500 ml ka 12 piece bhej do")
        order_id = turn["draft_order"]["order_id"]

        response = await client.post(
            f"/api/v1/orders/{order_id}/confirm", json={"retailer_confirmed": True}
        )
        assert response.status_code == 422

    async def test_a_stale_confirmation_is_rejected(self, client):
        session_id = await open_call(client)
        await say(client, session_id, "haan bol raha hoon")
        turn = await say(client, session_id, "Parachute 500 ml ka 10 piece bhej do")
        order_id = turn["draft_order"]["order_id"]

        snapshot = (
            await client.post(f"/api/v1/orders/{order_id}/readback")
        ).json()["snapshot_hash"]

        # The retailer changes their mind after the read-back.
        await client.patch(
            f"/api/v1/orders/{order_id}/items/{PARACHUTE_500}", json={"quantity": 15}
        )

        response = await client.post(
            f"/api/v1/orders/{order_id}/confirm",
            json={"retailer_confirmed": True, "snapshot_hash": snapshot},
        )
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "CONFIRMATION_STALE"

    async def test_declining_confirmation_does_not_confirm(self, client):
        session_id = await open_call(client)
        await say(client, session_id, "haan bol raha hoon")
        turn = await say(client, session_id, "Parachute 500 ml ka 10 piece bhej do")
        order_id = turn["draft_order"]["order_id"]
        snapshot = (
            await client.post(f"/api/v1/orders/{order_id}/readback")
        ).json()["snapshot_hash"]

        response = await client.post(
            f"/api/v1/orders/{order_id}/confirm",
            json={"retailer_confirmed": False, "snapshot_hash": snapshot},
        )
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "CONFIRMATION_REQUIRED"

    async def test_an_item_request_cannot_carry_a_price(self, client):
        """Structural: there is no field to put one in."""
        session_id = await open_call(client)
        await say(client, session_id, "haan bol raha hoon")
        turn = await say(client, session_id, "Parachute 500 ml ka 2 piece bhej do")
        order_id = turn["draft_order"]["order_id"]

        response = await client.post(
            f"/api/v1/orders/{order_id}/items",
            json={"sku_id": PARACHUTE_1L, "quantity": 1, "unit_price_inr": 1},
        )
        assert response.status_code == 422

    async def test_an_over_stock_quantity_is_refused_with_the_real_number(self, client):
        session_id = await open_call(client)
        await say(client, session_id, "haan bol raha hoon")
        turn = await say(client, session_id, "Parachute 500 ml ka 2 piece bhej do")
        order_id = turn["draft_order"]["order_id"]

        response = await client.post(
            f"/api/v1/orders/{order_id}/items",
            json={"sku_id": PARACHUTE_1L, "quantity": 500},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["applied"] is False
        assert body["available_units"] == 13
        assert body["question"]
        assert all(
            line["sku_id"] != PARACHUTE_1L for line in body["order"]["items"]
        )

    async def test_validate_never_auto_reduces_a_quantity(self, client):
        session_id = await open_call(client)
        await say(client, session_id, "haan bol raha hoon")
        turn = await say(client, session_id, "Parachute 500 ml ka 12 piece bhej do")
        order_id = turn["draft_order"]["order_id"]

        response = await client.post(f"/api/v1/orders/{order_id}/validate")
        body = response.json()
        assert body["ok"] is True
        assert body["lines"][0]["sku_id"] == PARACHUTE_500
        assert body["lines"][0]["requires_retailer_decision"] is False

    async def test_a_submitted_order_cannot_be_edited(self, client):
        session_id = await open_call(client)
        await say(client, session_id, "haan bol raha hoon")
        turn = await say(client, session_id, "Parachute 500 ml ka 3 piece bhej do")
        order_id = turn["draft_order"]["order_id"]
        snapshot = (
            await client.post(f"/api/v1/orders/{order_id}/readback")
        ).json()["snapshot_hash"]
        await client.post(
            f"/api/v1/orders/{order_id}/confirm",
            json={"retailer_confirmed": True, "snapshot_hash": snapshot},
        )
        await client.post(f"/api/v1/orders/{order_id}/submit")

        response = await client.patch(
            f"/api/v1/orders/{order_id}/items/{PARACHUTE_500}", json={"quantity": 99}
        )
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "ORDER_NOT_MUTABLE"

    async def test_a_duplicate_submit_does_not_create_a_second_order(self, client):
        session_id = await open_call(client)
        await say(client, session_id, "haan bol raha hoon")
        turn = await say(client, session_id, "Parachute 500 ml ka 4 piece bhej do")
        order_id = turn["draft_order"]["order_id"]
        snapshot = (
            await client.post(f"/api/v1/orders/{order_id}/readback")
        ).json()["snapshot_hash"]
        await client.post(
            f"/api/v1/orders/{order_id}/confirm",
            json={"retailer_confirmed": True, "snapshot_hash": snapshot},
        )

        first = await client.post(f"/api/v1/orders/{order_id}/submit")
        second = await client.post(f"/api/v1/orders/{order_id}/submit")
        assert first.status_code == 201
        assert second.status_code == 201
        assert first.json()["order_id"] == second.json()["order_id"]

    async def test_an_empty_order_cannot_be_read_back(self, client):
        session_id = await open_call(client)
        await say(client, session_id, "haan bol raha hoon")
        turn = await say(client, session_id, "Parachute 500 ml ka 2 piece bhej do")
        order_id = turn["draft_order"]["order_id"]
        await client.delete(f"/api/v1/orders/{order_id}/items/{PARACHUTE_500}")

        response = await client.post(f"/api/v1/orders/{order_id}/readback")
        assert response.status_code == 409
        assert response.json()["error"]["code"] == "EMPTY_ORDER"

    async def test_unknown_order_is_a_404(self, client):
        response = await client.get("/api/v1/orders/ord_nope")
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "ORDER_NOT_FOUND"


class TestOutcomeEndpoints:
    async def test_a_callback_can_be_recorded_by_the_operator(self, client):
        session_id = await open_call(client)
        response = await client.post(
            f"/api/v1/sessions/{session_id}/callbacks",
            json={"requested_time_text": "shaam 5 baje", "note": "busy"},
        )
        assert response.status_code == 201
        assert response.json()["requested_time"].endswith(("17:00:00+05:30", "17:00:00"))

        listed = (await client.get("/api/v1/callbacks")).json()["items"]
        assert len(listed) == 1

    async def test_an_escalation_requires_a_known_reason(self, client):
        session_id = await open_call(client)
        response = await client.post(
            f"/api/v1/sessions/{session_id}/escalations",
            json={"reason": "GIVE_A_DISCOUNT", "summary": "x"},
        )
        assert response.status_code == 422

    async def test_an_escalation_is_listed_for_a_human(self, client):
        session_id = await open_call(client)
        await client.post(
            f"/api/v1/sessions/{session_id}/escalations",
            json={"reason": "PREVIOUS_ORDER_COMPLAINT", "summary": "short delivery"},
        )
        items = (await client.get("/api/v1/escalations")).json()["items"]
        assert items[0]["reason"] == "PREVIOUS_ORDER_COMPLAINT"
        assert items[0]["status"] == "OPEN"

    async def test_an_insight_is_captured_without_an_order(self, client):
        session_id = await open_call(client)
        await client.post(
            f"/api/v1/sessions/{session_id}/insights",
            json={"note": "competitor scheme", "mentioned_brands": ["Nihar"]},
        )
        items = (await client.get("/api/v1/insights")).json()["items"]
        assert items[0]["mentioned_brands"] == ["Nihar"]

    async def test_do_not_call_blocks_the_next_call(self, client):
        session_id = await open_call(client, "R079")
        response = await client.post(
            f"/api/v1/sessions/{session_id}/do-not-call",
            json={"do_not_call": True, "note": "asked to be removed"},
        )
        assert response.status_code == 200
        assert response.json()["do_not_call"] is True

        blocked = await client.post("/api/v1/sessions", json={"retailer_id": "R079"})
        assert blocked.status_code == 409


class TestIntrospection:
    async def test_health_checks_the_database_rather_than_assuming_it(self, client):
        response = await client.get("/health")
        assert response.status_code == 200
        body = response.json()
        assert body["status"] == "ok"
        assert body["database"] == "ok"
        assert body["agent_provider"] == "mock"
        assert body["tool_count"] == 18
        assert body["data_as_of_date"] == "2026-11-20"

    async def test_the_tool_surface_is_published_and_has_no_escape_hatches(self, client):
        response = await client.get("/api/v1/tools")
        body = response.json()
        assert body["count"] == 18
        blob = response.text.lower()
        for forbidden in ("run_sql", "execute_query", "shell", "read_file", "set_price"):
            assert forbidden not in blob
        for tool in body["tools"]:
            assert not set(tool["parameters"]) & {"price", "discount", "unit_price"}

    async def test_speech_config_states_its_own_limits(self, client):
        response = await client.get("/api/v1/speech/config")
        body = response.json()
        assert body["voice_mode"] == "browser"
        unsupported = [
            item["language"] for item in body["languages"]
            if not item["browser_supported"]
        ]
        assert set(unsupported) == {"Odia", "Assamese"}
        assert body["known_limits"]

    async def test_server_side_speech_says_it_is_not_configured(self, client):
        """A stub transcript would be worse than an honest 501."""
        response = await client.post(
            "/api/v1/speech/stt", json={"audio_base64": "AAAA", "language": "Hindi"}
        )
        assert response.status_code == 501
