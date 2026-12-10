"""Call sessions: the conversation surface the console talks to.

Every turn response carries the session, the draft order and the tool trace, because
after any turn all three may have changed and a console that had to re-fetch them would
show a torn view -- a cart from before the turn beside a reply from after it.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Query, status

from app.api.deps import ConversationDep, ServicesDep
from app.api.v1.schemas import (
    CallbackRequest,
    DncRequest,
    EndCallRequest,
    EscalationRequest,
    InsightRequest,
    MessageRequest,
    SessionResponse,
    StartSessionRequest,
    StartSessionResponse,
    TurnResponse,
)
from app.application.orchestration.conversation_orchestrator import TurnOutcome
from app.domain.entities import ConversationSession
from app.domain.enums import ConversationStatus, Language

router = APIRouter(tags=["sessions"])

TRACE_LIMIT = 50


def _session_response(session: ConversationSession) -> SessionResponse:
    return SessionResponse(
        session_id=session.session_id,
        retailer_id=session.retailer_id,
        distributor_id=session.distributor_id,
        status=session.status.value,
        channel=session.channel,
        preferred_language=session.preferred_language.value,
        active_language=session.active_language.value,
        identity_confirmed=session.identity_confirmed,
        outcome=session.outcome.value if session.outcome else None,
        current_order_id=session.current_order_id,
        dnc_override_reason=session.dnc_override_reason,
    )


def _language(value: str | None) -> Language | None:
    return Language(value) if value else None


async def _turn_response(
    outcome: TurnOutcome, conversations: ConversationDep, services: ServicesDep
) -> TurnResponse:
    draft = (
        await services.orders.to_dict(outcome.order, include_validation=True)
        if outcome.order is not None and outcome.order.lines
        else None
    )
    return TurnResponse(
        message=(
            {
                "message_id": outcome.reply.message_id,
                "speaker": outcome.reply.speaker.value,
                "text": outcome.reply.content,
                "language": (
                    outcome.reply.language.value if outcome.reply.language else None
                ),
                "created_at": outcome.reply.created_at.isoformat(),
                "metadata": outcome.reply.metadata,
            }
            if outcome.reply else None
        ),
        session=_session_response(outcome.session),
        draft_order=draft,
        needs_confirmation=(
            outcome.session.status is ConversationStatus.AWAITING_ORDER_CONFIRMATION
        ),
        consent_signal=outcome.consent_kind.value,
        iterations=outcome.iterations,
        hit_iteration_limit=outcome.hit_iteration_limit,
        language_switched=outcome.language_switched,
        status_refusal=outcome.status_refusal,
        tool_trace=await conversations.tool_trace(
            outcome.session.session_id, limit=TRACE_LIMIT
        ),
    )


@router.post(
    "/sessions", response_model=StartSessionResponse, status_code=status.HTTP_201_CREATED
)
async def start_session(
    payload: StartSessionRequest,
    conversations: ConversationDep,
    services: ServicesDep,
) -> StartSessionResponse:
    """Open a call.

    Rejected with 409 RETAILER_NOT_CALLABLE for a do-not-call retailer unless
    ``override_reason`` is supplied, which is then stored on the session.
    """
    opening = await conversations.start_call(
        payload.retailer_id,
        channel=payload.channel,
        language=_language(payload.language),
        override_reason=payload.override_reason,
    )
    turn = await _turn_response(opening.greeting, conversations, services)
    return StartSessionResponse(
        session=_session_response(opening.session),
        initial_message=opening.greeting.reply_text or None,
        retailer_profile=opening.retailer_profile,
        call_priority=opening.call_priority,
        turn=turn.model_dump(),
    )


@router.get("/sessions/{session_id}", response_model=SessionResponse)
async def get_session(session_id: str, conversations: ConversationDep) -> SessionResponse:
    return _session_response(await conversations.get_session(session_id))


@router.post("/sessions/{session_id}/messages", response_model=TurnResponse)
async def post_message(
    session_id: str,
    payload: MessageRequest,
    conversations: ConversationDep,
    services: ServicesDep,
) -> TurnResponse:
    outcome = await conversations.handle_message(
        session_id, payload.text, language=_language(payload.language)
    )
    return await _turn_response(outcome, conversations, services)


@router.get("/sessions/{session_id}/transcript")
async def transcript(
    session_id: str,
    conversations: ConversationDep,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> dict[str, Any]:
    return {
        "session_id": session_id,
        "messages": await conversations.transcript(session_id, limit=limit),
    }


@router.get("/sessions/{session_id}/trace")
async def trace(
    session_id: str,
    conversations: ConversationDep,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> dict[str, Any]:
    """The call's tool-call history.

    The console's reasoning drawer reads this. It is also the audit answer to "where
    did that stock number come from".
    """
    return {
        "session_id": session_id,
        "events": await conversations.tool_trace(session_id, limit=limit),
    }


@router.post("/sessions/{session_id}/callbacks", status_code=status.HTTP_201_CREATED)
async def create_callback(
    session_id: str,
    payload: CallbackRequest,
    conversations: ConversationDep,
    services: ServicesDep,
) -> dict[str, Any]:
    session = await conversations.get_session(session_id)
    task = await services.callbacks.schedule(
        retailer_id=session.retailer_id,
        session_id=session_id,
        requested_text=payload.requested_time_text,
        note=payload.note,
    )
    return {
        "task_id": task.task_id,
        "retailer_id": task.retailer_id,
        "requested_time": (
            task.requested_time.isoformat() if task.requested_time else None
        ),
        "requested_window_raw": task.requested_window_raw,
        "status": task.status,
    }


@router.post("/sessions/{session_id}/escalations", status_code=status.HTTP_201_CREATED)
async def create_escalation(
    session_id: str,
    payload: EscalationRequest,
    conversations: ConversationDep,
    services: ServicesDep,
) -> dict[str, Any]:
    session = await conversations.get_session(session_id)
    escalation = await services.escalations.create(
        retailer_id=session.retailer_id,
        session_id=session_id,
        reason=payload.reason,
        summary=payload.summary,
    )
    return {
        "escalation_id": escalation.escalation_id,
        "reason": escalation.reason.value,
        "status": escalation.status,
    }


@router.post("/sessions/{session_id}/insights", status_code=status.HTTP_201_CREATED)
async def create_insight(
    session_id: str,
    payload: InsightRequest,
    conversations: ConversationDep,
    services: ServicesDep,
) -> dict[str, Any]:
    session = await conversations.get_session(session_id)
    insight = await services.insights.record(
        retailer_id=session.retailer_id,
        session_id=session_id,
        category=payload.category,
        note=payload.note,
        mentioned_brands=tuple(payload.mentioned_brands),
    )
    return {"insight_id": insight.insight_id, "category": insight.category}


@router.post("/sessions/{session_id}/do-not-call")
async def set_do_not_call(
    session_id: str,
    payload: DncRequest,
    conversations: ConversationDep,
    services: ServicesDep,
) -> dict[str, Any]:
    session = await conversations.get_session(session_id)
    return await services.dnc.set_do_not_call(
        retailer_id=session.retailer_id,
        value=payload.do_not_call,
        session_id=session_id,
        source="OPERATOR",
        note=payload.note,
    )


@router.post("/sessions/{session_id}/end", response_model=SessionResponse)
async def end_session(
    session_id: str, payload: EndCallRequest, conversations: ConversationDep
) -> SessionResponse:
    return _session_response(
        await conversations.end_call(session_id, outcome=payload.outcome)
    )
