"""What the agent reports about the retailer, in its own words rather than ours.

These two tools exist to stop the orchestrator reading sentences with regular
expressions. The old arrangement had it match patterns against text -- including text
the agent itself had just written -- to recover facts the agent already knew: did I
just offer something, and did they tell me they are stocked? Pattern matching cannot
answer that for ten languages, and every new phrasing added another pattern.

So the agent is asked instead. It is the component that understands language; it
reports a typed signal, and the deterministic rules act on that. The patterns remain
as a fallback for the turns where nothing is reported and for the deterministic agent,
which has no model and needs a vocabulary of its own.

Neither tool decides anything. ``offer_product`` records what was raised;
``note_retailer_signal`` records what was heard. Every consequence -- what gets
declined, when the call closes -- is still worked out in code from those values, and
an order still cannot be submitted on anything either of them says.
"""

from __future__ import annotations

from typing import Any

from app.infrastructure.mcp.tool_registry import ToolContext, registry


@registry.register("offer_product")
async def offer_product(
    context: ToolContext, arguments: dict[str, Any]
) -> dict[str, Any]:
    sku_id = str(arguments.get("sku_id") or "").strip()
    if not sku_id:
        return {
            "recorded": False,
            "reason_code": "MISSING_SKU",
            "next_step": "Pass the sku_id of the product you are naming.",
        }

    product = (await context.services.catalog.get_many([sku_id])).get(sku_id)
    if product is None:
        # The same rule as check_inventory: an id that is not in the catalogue is a
        # wrong id, and recording it would quietly poison the call's memory with a
        # product that does not exist.
        return {
            "recorded": False,
            "reason_code": "UNKNOWN_SKU",
            "sku_id": sku_id,
            "next_step": (
                f"{sku_id} is not a SKU in this catalogue. Use the sku_id from the "
                f"ranked list, or call search_products by name."
            ),
        }

    proposed = bool(arguments.get("asked_for_the_order"))
    if proposed:
        context.session.record_offer(
            [sku_id], now=context.services.clock.now()
        )
    context.note_raised([sku_id])

    return {
        "recorded": True,
        "sku_id": sku_id,
        "display_name": product.display_name,
        "asked_for_the_order": proposed,
        "awaiting_their_answer": proposed,
    }


@registry.register("note_retailer_signal")
async def note_retailer_signal(
    context: ToolContext, arguments: dict[str, Any]
) -> dict[str, Any]:
    signal = {
        "has_stock_already": bool(arguments.get("has_stock_already")),
        "about_sku_ids": [
            str(sku) for sku in (arguments.get("about_sku_ids") or []) if sku
        ],
        "wants_to_end_call": bool(arguments.get("wants_to_end_call")),
        "not_the_retailer": bool(arguments.get("not_the_retailer")),
        "interest": arguments.get("interest") or "UNCLEAR",
        "evidence": arguments.get("evidence") or context.utterance,
    }
    context.note_signal(signal)

    return {
        "noted": True,
        **signal,
        "next_step": (
            "Noted. Act on it in what you say next: if they are stocked, do not argue "
            "the point; if they want to hang up, say goodbye and call end_call."
        ),
    }
