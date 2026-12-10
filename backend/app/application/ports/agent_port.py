"""Agent port and the provider-neutral DTOs that cross it.

The point of this boundary is that the orchestrator cannot tell a deterministic
MockAgent from a Gemini-backed one. That is what makes the 19 scenario tests runnable
with no API key, and what makes a live demo survive an API outage by flipping one
environment variable.

Everything a model returns is untrusted input. ``ToolRequest.arguments`` arrives as a
free-form dict and is validated server-side before anything happens.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from app.domain.entities import ConversationMessage
from app.domain.enums import ConversationStatus, Language


@dataclass(frozen=True, slots=True)
class ToolRequest:
    call_id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ToolResult:
    call_id: str
    name: str
    success: bool
    data: dict[str, Any] = field(default_factory=dict)
    error_code: str | None = None
    user_safe_message: str | None = None

    def for_model(self) -> dict[str, Any]:
        """What the model is shown. Never a stack trace, never raw SQL."""
        if self.success:
            return {"ok": True, "result": self.data}
        return {
            "ok": False,
            "error_code": self.error_code,
            "message": self.user_safe_message,
        }


@dataclass(frozen=True, slots=True)
class AgentContext:
    """The bounded snapshot an agent sees for one turn.

    Bounded in two senses: a message limit, and a *disclosure* limit. When
    ``identity_confirmed`` is false the retailer-specific sections are withheld, so a
    model cannot reveal purchase history to whoever happened to answer the phone even
    if it is asked to.
    """

    session_id: str
    retailer_id: str
    status: ConversationStatus
    active_language: Language
    preferred_language: Language
    identity_confirmed: bool
    retailer_profile: dict[str, Any]
    purchase_summary: list[dict[str, Any]]
    recommendations: list[dict[str, Any]]
    draft_order: dict[str, Any] | None
    pending_clarification: str | None
    messages: list[ConversationMessage]
    allowed_tools: list[dict[str, Any]]
    tool_results: list[ToolResult] = field(default_factory=list)
    turn_hints: dict[str, Any] = field(default_factory=dict)

    def with_tools(self, tools: list[dict[str, Any]]) -> AgentContext:
        import dataclasses

        return dataclasses.replace(self, allowed_tools=tools)

    def with_tool_result(self, result: ToolResult) -> AgentContext:
        import dataclasses

        return dataclasses.replace(self, tool_results=[*self.tool_results, result])


@dataclass(frozen=True, slots=True)
class AgentTurnResult:
    kind: Literal["final", "tool_calls", "clarification"]
    text: str | None = None
    tool_calls: list[ToolRequest] = field(default_factory=list)
    language: Language | None = None
    proposed_status: ConversationStatus | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


class AgentPort(Protocol):
    @property
    def provider_name(self) -> str: ...

    async def process_turn(self, context: AgentContext) -> AgentTurnResult: ...


class MCPToolPort(Protocol):
    async def list_tools(self) -> list[dict[str, Any]]: ...
    async def call_tool(
        self, name: str, arguments: dict[str, Any], *, call_id: str
    ) -> ToolResult: ...
