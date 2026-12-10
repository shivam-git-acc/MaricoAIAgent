"""Identity, retailer context and recommendation tools.

Every handler here passes ``disclose=context.may_disclose`` rather than deciding for
itself what is safe to return. That single flag is the CS15 gate: if whoever answered
the phone has not confirmed they are from this outlet, the purchase history is simply
not in the payload the model receives, so no prompt instruction and no model mistake
can leak it.
"""

from __future__ import annotations

from typing import Any

from app.application.orchestration import state_machine
from app.domain.enums import ConversationStatus
from app.domain.exceptions import IdentityNotConfirmed
from app.infrastructure.mcp.tool_registry import ToolContext, registry


@registry.register("confirm_retailer_identity")
async def confirm_retailer_identity(
    context: ToolContext, arguments: dict[str, Any]
) -> dict[str, Any]:
    confirmed = bool(arguments.get("confirmed"))
    stated_name = arguments.get("stated_name") or ""

    if not confirmed:
        # Somebody else answered. Record it, keep the gate shut, and tell the agent in
        # terms it can act on: the only correct next move is to end the call politely.
        return {
            "identity_confirmed": False,
            "disclosure_allowed": False,
            "next_step": (
                "This is not the retailer. Do not discuss the account, the order "
                "history or any product detail. Apologise, ask when the owner is "
                "available if they offer it, and close the call."
            ),
        }

    context.session.confirm_identity(now=context.services.clock.now())
    if context.session.status is ConversationStatus.IDENTIFYING:
        # The tool that performs the action owns the transition. Identifying is what
        # this stage of the call was for, and it is now done, so the call becomes an
        # ordinary active one -- which is also what makes the order tools reachable.
        state_machine.require_legal(context.session.status, ConversationStatus.ACTIVE)
        context.session.status = ConversationStatus.ACTIVE
    await context.services.conversations.save_session(context.session)
    retailer_context = await context.retailer_context()
    return {
        "identity_confirmed": True,
        "disclosure_allowed": True,
        "stated_name": stated_name,
        "outlet_name": retailer_context.retailer.name,
        "next_step": "Identity confirmed. You may now discuss the account.",
    }


@registry.register("get_retailer_context")
async def get_retailer_context(
    context: ToolContext, arguments: dict[str, Any]
) -> dict[str, Any]:
    retailer_context = await context.retailer_context()
    disclose = context.may_disclose

    payload: dict[str, Any] = {
        "profile": retailer_context.profile_dict(disclose=disclose),
        "purchase_summary": retailer_context.purchase_summary(disclose=disclose),
        "as_of_date": context.services.clock.as_of().isoformat(),
        "active_language": context.session.active_language.value,
    }
    if disclose:
        payload["reorder_due_count"] = retailer_context.reorder_due_count
        payload["call_priority"] = await context.services.retailer_context.call_priority(
            retailer_context
        )
        # Said explicitly because the distinction is easy for a model to blur, and
        # blurring it produces the single most damaging kind of false claim: telling a
        # retailer what is on their own shelf.
        payload["data_caveat"] = (
            "Purchase history is what this retailer bought from the distributor. It "
            "does not tell you what is on their shelf now or what has sold through. "
            "Ask them; do not assert."
        )
    else:
        payload["disclosure_blocked"] = True
    return payload


@registry.register("get_recommendations")
async def get_recommendations(
    context: ToolContext, arguments: dict[str, Any]
) -> dict[str, Any]:
    if not context.may_disclose:
        raise IdentityNotConfirmed(
            "recommendations depend on purchase history and cannot be produced before "
            "identity is confirmed",
            retailer_id=context.retailer_id,
        )

    retailer_context = await context.retailer_context()
    limit = arguments.get("limit")
    recommendations = await context.services.recommendations.for_retailer(
        retailer_context, limit=limit
    )
    return {
        "count": len(recommendations),
        "recommendations": [item.to_dict() for item in recommendations],
        "note": (
            "Ranked and already filtered to what the distributor can supply. An empty "
            "list means there is nothing worth suggesting -- say so rather than "
            "inventing a pitch."
        ),
    }
