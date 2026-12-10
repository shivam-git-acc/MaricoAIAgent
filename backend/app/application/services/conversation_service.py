"""Opening, running and closing a call.

Session creation is where the do-not-call rule actually bites. It is checked here, at
the point a call would begin, rather than left to the agent to notice: a retailer who
has asked not to be called must not be dialled, and nothing a model does or fails to do
should be able to change that.

An override exists because a genuine need does arise -- a service callback the retailer
themselves asked for -- but it demands a written reason, and the reason is stored on the
session. An override nobody can account for afterwards is not a control.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from app.application.orchestration.conversation_orchestrator import (
    ConversationOrchestrator,
    TurnOutcome,
)
from app.application.ports.agent_port import AgentPort
from app.container import Services
from app.domain.entities import ConversationSession
from app.domain.enums import CallOutcome, ConversationStatus, Language
from app.domain.exceptions import RetailerNotFound, SessionNotFound
from app.domain.rules.dnc_rules import require_callable


@dataclass(frozen=True, slots=True)
class CallOpening:
    """A new call, plus the opening line the agent leads with."""

    session: ConversationSession
    greeting: TurnOutcome
    retailer_profile: dict[str, Any]
    call_priority: dict[str, Any]


class ConversationService:
    def __init__(self, services: Services, agent: AgentPort) -> None:
        self._services = services
        self._agent = agent
        self._orchestrator = ConversationOrchestrator(services, agent)

    @property
    def orchestrator(self) -> ConversationOrchestrator:
        return self._orchestrator

    async def start_call(
        self,
        retailer_id: str,
        *,
        channel: str = "CHAT",
        language: Language | None = None,
        override_reason: str | None = None,
    ) -> CallOpening:
        services = self._services
        context = await services.retailer_context.get(retailer_id)

        # Raises RetailerNotCallable unless an accountable reason is supplied. Checked
        # against the stored records rather than the derived eligibility, so the rule
        # is evaluated from source at the moment the call would be placed.
        if context.preferences is None:
            raise RetailerNotFound(
                f"no preference record for {retailer_id!r}", retailer_id=retailer_id
            )
        require_callable(
            context.retailer, context.preferences, override_reason=override_reason
        )

        now = services.clock.now()
        preferred = context.retailer.preferred_language
        session = ConversationSession(
            session_id=f"sess_{uuid.uuid4().hex[:12]}",
            retailer_id=retailer_id,
            distributor_id=context.distributor_id,
            status=ConversationStatus.IDENTIFYING,
            channel=channel,
            preferred_language=preferred,
            active_language=language or preferred,
            identity_confirmed=False,
            dnc_override_reason=override_reason,
            created_at=now,
            updated_at=now,
        )
        session = await services.conversations.save_session(session)

        # An empty utterance: nobody has said anything yet, so the agent opens.
        greeting = await self._orchestrator.handle_turn(session, "")

        return CallOpening(
            session=greeting.session,
            greeting=greeting,
            retailer_profile=context.profile_dict(disclose=False),
            call_priority=await services.retailer_context.call_priority(context),
        )

    async def get_session(self, session_id: str) -> ConversationSession:
        session = await self._services.conversations.get_session(session_id)
        if session is None:
            raise SessionNotFound(f"no session {session_id!r}", session_id=session_id)
        return session

    async def handle_message(
        self, session_id: str, utterance: str, *, language: Language | None = None
    ) -> TurnOutcome:
        session = await self.get_session(session_id)
        return await self._orchestrator.handle_turn(
            session, utterance, language=language
        )

    async def end_call(
        self, session_id: str, *, outcome: CallOutcome = CallOutcome.ABANDONED
    ) -> ConversationSession:
        """Close a call from the operator's side.

        Used when the line drops or the console closes the call. A session left open
        forever would make every report of call outcomes wrong.
        """
        session = await self.get_session(session_id)
        if session.status.is_terminal:
            return session

        now = self._services.clock.now()
        session.outcome = outcome
        session.status = (
            ConversationStatus.COMPLETED
            if outcome is not CallOutcome.ABANDONED
            else ConversationStatus.CANCELLED
        )
        session.ended_at = now
        session.updated_at = now
        return await self._services.conversations.save_session(session)

    async def transcript(self, session_id: str, *, limit: int = 100) -> list[dict[str, Any]]:
        messages = await self._services.conversations.recent_messages(
            session_id, limit=limit
        )
        return [
            {
                "message_id": message.message_id,
                "speaker": message.speaker.value,
                # "text", matching the per-turn message. The same field under two
                # names on one API is how a client ends up rendering an empty bubble.
                "text": message.content,
                "language": message.language.value if message.language else None,
                "created_at": message.created_at.isoformat(),
                "metadata": message.metadata,
            }
            for message in messages
        ]

    async def tool_trace(self, session_id: str, *, limit: int = 100) -> list[dict[str, Any]]:
        """The call's tool-call history.

        This is what the console's reasoning drawer renders, and what makes it
        checkable that a claim the agent made came from a tool rather than from the
        model's imagination.
        """
        events = await self._services.conversations.events(session_id, limit=limit)
        return [
            {
                "event_id": event.event_id,
                "call_id": event.call_id,
                "tool_name": event.tool_name,
                "arguments": event.arguments,
                "success": event.success,
                "error_code": event.error_code,
                "result_summary": event.result_summary,
                "latency_ms": event.latency_ms,
                "iteration": event.iteration,
                "created_at": event.created_at.isoformat(),
            }
            for event in events
        ]


def build_conversation_service(
    services: Services, agent: AgentPort | None = None
) -> ConversationService:
    from app.container import build_agent

    return ConversationService(services, agent or build_agent(services.settings))
