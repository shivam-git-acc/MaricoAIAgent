"""What a bare "haan" means.

The deterministic agent is not only the test harness: it answers any turn the model
fails, mid-call, in front of a retailer. So its reading of a one-word reply has to be
as careful as the model's, and it is the one that can be pinned down in a test.

The case these exist for: the agent offered a product, the retailer said "haa", and the
agent read the order back -- quietly dropping the thing they had just agreed to buy.
The next "haan" then placed an order that never contained it.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
from typing import Any

from app.application.ports.agent_port import AgentContext, ToolResult
from app.domain.entities.conversation import ConversationMessage
from app.domain.enums import ConversationStatus, Language, Speaker
from app.infrastructure.agents.mock_agent import MockAgent
from app.infrastructure.agents.phrasebook import say
from app.infrastructure.mcp.tool_registry import registry

NOW = dt.datetime(2026, 11, 20, 17, 30, tzinfo=dt.timezone.utc)

OATS = {
    "sku_id": "P011", "product_name": "Saffola Masala Oats",
    "display_name": "Saffola Masala Oats 40 g", "type": "REPLENISHMENT",
    "reason_codes": ["REORDER_DUE"], "explanation": "38 days since last order",
    "available_stock_units": 40, "stock_status": "Available",
    "unit_price_inr": "Rs 16", "selling_unit": "sachet",
}
SERUM = {
    **OATS, "sku_id": "P013", "product_name": "Livon Serum",
    "display_name": "Livon Serum 50 ml", "selling_unit": "piece",
}


def context(
    utterance: str,
    *,
    asked: str | None = None,
    recommendations: list[dict[str, Any]] | None = None,
    draft_order: dict[str, Any] | None = None,
    status: ConversationStatus = ConversationStatus.ACTIVE,
) -> AgentContext:
    hints: dict[str, Any] = {"as_of_date": "2026-11-20"}
    if asked:
        hints["answering_your_question"] = asked
    return AgentContext(
        session_id="s1",
        retailer_id="R002",
        status=status,
        active_language=Language.HINDI,
        preferred_language=Language.HINDI,
        identity_confirmed=True,
        retailer_profile={"outlet_name": "Modern Kirana Store", "city": "Lucknow"},
        purchase_summary=[],
        recommendations=recommendations if recommendations is not None else [OATS],
        draft_order=draft_order,
        pending_clarification=None,
        messages=[ConversationMessage(
            message_id="m1", session_id="s1", speaker=Speaker.RETAILER,
            content=utterance, created_at=NOW, language=Language.HINDI,
        )],
        allowed_tools=registry.schemas([
            "add_order_item", "update_order_item", "get_recommendations",
            "check_inventory", "request_order_confirmation",
        ]),
        turn_hints=hints,
    )


CART = {
    "items": [{
        "sku_id": "P005", "display_name": "Parachute Advansed Aloe Vera 200 ml",
        "quantity_units": 5, "selling_unit": "piece",
    }],
    "subtotal_inr": "Rs 500",
}


async def test_a_yes_to_a_product_offer_asks_how_many() -> None:
    agent = MockAgent()
    result = await agent.process_turn(context(
        "haa",
        asked="Saffola Masala Oats 40 g bhi khatm hone ko hai, uska bhi bhej dun?",
        draft_order=CART,
    ))

    assert result.kind == "clarification"
    assert "Saffola Masala Oats 40 g" in result.text
    assert "?" in result.text


async def test_the_order_is_not_read_back_over_that_yes() -> None:
    """Reading back here is how the agreed product disappears: the read-back names
    only what is already in the cart, and the next yes places exactly that."""
    agent = MockAgent()
    result = await agent.process_turn(context(
        "haa",
        asked="Saffola Masala Oats 40 g bhi bhej dun?",
        draft_order=CART,
    ))

    assert result.kind != "tool_calls"
    assert not result.tool_calls


async def test_a_yes_to_a_list_of_products_asks_which() -> None:
    """Three products in one question. A yes to all three is not a choice of one."""
    agent = MockAgent()
    result = await agent.process_turn(context(
        "haa",
        asked=(
            "Ye lag raha hai: Saffola Masala Oats 40 g; Livon Serum 50 ml. "
            "Bataiye kya bhejun?"
        ),
        recommendations=[OATS, SERUM],
    ))

    assert "Saffola Masala Oats 40 g" in result.text
    assert "Livon Serum 50 ml" in result.text


async def test_a_yes_to_the_order_still_reads_it_back() -> None:
    """The question named no product, so the yes is about the order itself."""
    agent = MockAgent()
    result = await agent.process_turn(context(
        "haan",
        asked="Aur kuch chahiye, ya order final kar dun?",
        draft_order=CART,
    ))

    assert result.kind == "tool_calls"
    assert [call.name for call in result.tool_calls] == ["request_order_confirmation"]


async def test_a_product_already_in_the_order_is_not_offered_again() -> None:
    """The question mentions it because it was just added, not because it is on
    offer. Treating that as an offer would ask how many of something they just said."""
    agent = MockAgent()
    result = await agent.process_turn(context(
        "haan",
        asked="Saffola Masala Oats 40 g x 6 sachet likh liya. Aur kuch chahiye?",
        recommendations=[OATS],
        draft_order={
            "items": [{
                "sku_id": "P011", "display_name": "Saffola Masala Oats 40 g",
                "quantity_units": 6, "selling_unit": "sachet",
            }],
            "subtotal_inr": "Rs 96",
        },
    ))

    assert result.kind == "tool_calls"
    assert [call.name for call in result.tool_calls] == ["request_order_confirmation"]


async def test_every_reply_says_which_agent_produced_it() -> None:
    """A call can be answered by the model on one turn and this agent on the next.
    Without the provider on the result, the transcript cannot say which."""
    agent = MockAgent()
    result = await agent.process_turn(context("haan main hi bol raha hoon"))

    assert result.metadata["provider"] == "mock"


async def test_adding_a_line_offers_the_next_ranked_product() -> None:
    """The only moment a second product can be sold is while the order is open: once
    it is submitted the call is over and nothing can be added to it."""
    agent = MockAgent()
    added = ToolResult(
        call_id="c1", name="add_order_item", success=True,
        data={
            "added": True,
            "line": {
                "sku_id": "P005", "display_name": "Parachute Advansed Aloe Vera 200 ml",
                "quantity_units": 5, "selling_unit": "piece",
            },
        },
    )
    turn = context("5 bhej do", recommendations=[OATS], draft_order=CART)
    result = await agent.process_turn(dataclasses.replace(turn, tool_results=[added]))

    assert "Saffola Masala Oats 40 g" in result.text
    assert "?" in result.text


def _added(sku_id: str = "P005", name: str = "Parachute Advansed Aloe Vera 200 ml"):
    return ToolResult(
        call_id="c1", name="add_order_item", success=True,
        data={"added": True, "line": {
            "sku_id": sku_id, "display_name": name,
            "quantity_units": 5, "selling_unit": "piece",
        }},
    )


def _after(turn: AgentContext, *said: str) -> AgentContext:
    """The same turn, with lines the agent has already spoken on this call."""
    return dataclasses.replace(turn, tool_results=[_added()], messages=[
        *(
            ConversationMessage(
                message_id=f"m{index}", session_id="s1", speaker=Speaker.AGENT,
                content=text, created_at=NOW, language=Language.HINDI,
            )
            for index, text in enumerate(said)
        ),
        *turn.messages,
    ])


async def test_a_product_already_offered_is_not_offered_again() -> None:
    """A suggestion they heard and did not take is one they declined. Asking twice
    turns a useful suggestion into a nuisance."""
    agent = MockAgent()
    turn = _after(
        context("5 bhej do", recommendations=[OATS], draft_order=CART),
        say(Language.HINDI, "cross_sell", display="Saffola Masala Oats 40 g"),
    )
    result = await agent.process_turn(turn)

    assert result.text.count("Saffola Masala Oats 40 g") == 0


async def test_listing_a_product_in_the_opening_pitch_is_not_an_offer() -> None:
    """The pitch names three products at once. A retailer picking one of them has not
    declined the other two -- they have not been asked about either of them yet, and
    treating the list as three refusals is how the call never cross-sells at all."""
    agent = MockAgent()
    turn = _after(
        context("5 bhej do", recommendations=[OATS], draft_order=CART),
        "Ye lag raha hai: Parachute Advansed Aloe Vera 200 ml; "
        "Saffola Masala Oats 40 g. Bataiye kya bhejun?",
    )
    result = await agent.process_turn(turn)

    assert "Saffola Masala Oats 40 g" in result.text


async def test_an_out_of_stock_product_is_never_offered() -> None:
    agent = MockAgent()
    added = ToolResult(
        call_id="c1", name="add_order_item", success=True,
        data={"added": True, "line": {
            "sku_id": "P005", "display_name": "Parachute Advansed Aloe Vera 200 ml",
            "quantity_units": 5, "selling_unit": "piece",
        }},
    )
    turn = context(
        "5 bhej do",
        recommendations=[{**OATS, "stock_status": "Out of stock"}],
        draft_order=CART,
    )
    result = await agent.process_turn(dataclasses.replace(turn, tool_results=[added]))

    assert "Saffola Masala Oats 40 g" not in result.text
    assert "?" in result.text, "it still asks whether they want anything else"
