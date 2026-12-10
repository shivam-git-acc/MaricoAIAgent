"""Outcomes other than an order.

A call that ends without an order is not a failed call. These five tools exist so that
every ending is a recorded, actionable result: a callback with a time, an escalation a
human can pick up, an insight the category team can use, a do-not-call flag that is
honoured from the next call onward, or an explicit closing outcome.

None of them claims anything on a human's behalf. ``create_escalation`` creates a task
and says so; it never tells the retailer their issue has been resolved.
"""

from __future__ import annotations

from typing import Any

from app.domain.enums import CallOutcome, ConversationStatus, EscalationReason
from app.infrastructure.mcp.tool_registry import ToolContext, registry

_OUTCOME_STATUS: dict[CallOutcome, ConversationStatus] = {
    CallOutcome.ORDER_SUBMITTED: ConversationStatus.COMPLETED,
    CallOutcome.NO_ORDER_REFUSED: ConversationStatus.COMPLETED,
    CallOutcome.CALLBACK_SCHEDULED: ConversationStatus.CALLBACK_REQUESTED,
    CallOutcome.ESCALATED: ConversationStatus.ESCALATION_REQUESTED,
    CallOutcome.DNC_REQUESTED: ConversationStatus.COMPLETED,
    CallOutcome.WRONG_RETAILER: ConversationStatus.COMPLETED,
    CallOutcome.INSIGHT_CAPTURED: ConversationStatus.COMPLETED,
    CallOutcome.BLOCKED_DNC: ConversationStatus.BLOCKED,
    CallOutcome.ABANDONED: ConversationStatus.CANCELLED,
}


@registry.register("schedule_callback")
async def schedule_callback(
    context: ToolContext, arguments: dict[str, Any]
) -> dict[str, Any]:
    task = await context.services.callbacks.schedule(
        retailer_id=context.retailer_id,
        session_id=context.session_id,
        requested_text=arguments.get("requested_time_text"),
        note=arguments.get("note", ""),
    )
    context.session.status = ConversationStatus.CALLBACK_REQUESTED
    await context.services.conversations.save_session(context.session)

    return {
        "task_id": task.task_id,
        "requested_time": task.requested_time.isoformat() if task.requested_time else None,
        "requested_window_raw": task.requested_window_raw,
        "parsed": task.requested_time is not None,
        "next_step": (
            "Repeat the time back so they know it was recorded, thank them and close. "
            "Do not continue selling."
            if task.requested_time is not None
            else "Their wording did not give a clear time -- ask once for a time that "
                 "suits them, then close."
        ),
    }


def _with_the_retailers_own_words(summary: str, utterance: str | None) -> str:
    """Append the sentence that triggered the escalation, verbatim.

    The summary is the first and often the only thing the person who picks this up
    reads. A live model wrote "Retailer complained that the previous order had a
    quantity shortage of 2 pieces" for a retailer who said "do piece kam the" -- a fair
    paraphrase, in the wrong language, with the actual words gone. A rep calling that
    shop back needs to know what was said, not a translation of it, and a complaint
    about a short delivery is a commercial dispute whose record should quote rather
    than summarise.

    The transcript is attached too, but a transcript is something you have to go and
    read. This keeps the quote where the eye already is. Appended rather than
    substituted, because the model's own one-line framing is genuinely useful -- and
    skipped when the words are already there, so a summary that quoted them is not made
    to quote them twice.
    """
    spoken = (utterance or "").strip()
    if not spoken or spoken in summary:
        return summary
    return f'{summary.rstrip()} Retailer said: "{spoken}"'


@registry.register("create_escalation")
async def create_escalation(
    context: ToolContext, arguments: dict[str, Any]
) -> dict[str, Any]:
    reason = EscalationReason(arguments["reason"])
    escalation = await context.services.escalations.create(
        retailer_id=context.retailer_id,
        session_id=context.session_id,
        reason=reason,
        summary=_with_the_retailers_own_words(
            str(arguments["summary"]), context.utterance
        ),
    )
    context.session.status = ConversationStatus.ESCALATION_REQUESTED
    await context.services.conversations.save_session(context.session)

    return {
        "escalation_id": escalation.escalation_id,
        "reason": reason.value,
        "status": escalation.status,
        "next_step": (
            "Tell them a sales representative will follow up, and say when if you know "
            "it. Do not promise an outcome, a credit, a replacement or a price, and do "
            "not say the issue has been resolved."
        ),
    }


@registry.register("record_market_insight")
async def record_market_insight(
    context: ToolContext, arguments: dict[str, Any]
) -> dict[str, Any]:
    insight = await context.services.insights.record(
        retailer_id=context.retailer_id,
        session_id=context.session_id,
        category=arguments.get("category", "GENERAL"),
        note=arguments["note"],
        mentioned_brands=tuple(arguments.get("mentioned_brands") or ()),
    )
    return {
        "insight_id": insight.insight_id,
        "category": insight.category,
        "next_step": (
            "Thank them for telling you. This is logged for the sales team -- do not "
            "promise a response to it."
        ),
    }


@registry.register("set_do_not_call")
async def set_do_not_call(
    context: ToolContext, arguments: dict[str, Any]
) -> dict[str, Any]:
    result = await context.services.dnc.set_do_not_call(
        retailer_id=context.retailer_id,
        value=True,
        session_id=context.session_id,
        source="RETAILER_REQUEST",
        note=arguments.get("note", ""),
    )
    result["next_step"] = (
        "Confirm that they will not be called again, apologise for the disturbance and "
        "close the call. Do not make a final offer."
    )
    return result


@registry.register("end_call")
async def end_call(context: ToolContext, arguments: dict[str, Any]) -> dict[str, Any]:
    outcome = CallOutcome(arguments["outcome"])
    now = context.services.clock.now()

    context.session.outcome = outcome
    context.session.status = _OUTCOME_STATUS.get(outcome, ConversationStatus.COMPLETED)
    context.session.ended_at = now
    context.session.updated_at = now
    await context.services.conversations.save_session(context.session)

    return {
        "ended": True,
        "outcome": outcome.value,
        "status": context.session.status.value,
        "summary": arguments.get("summary", ""),
    }
