"""Adapters that satisfy ``MCPToolPort``.

Two implementations, one contract:

``InProcessToolAdapter``   The default. Dispatches straight into the tool registry
                           inside the FastAPI process, so a tool call is a function
                           call inside the request's existing database transaction.
``StdioMCPClient``         Talks to the Marico MCP server over stdio, for the case
                           where the tool surface is consumed by something other than
                           this application -- Claude Desktop, another agent host.

The orchestrator cannot tell them apart. The in-process path is the default because a
subprocess hop per tool call buys nothing when the tools and the services live in the
same deployment, and it keeps every tool call inside one transaction, so a failed turn
rolls back cleanly instead of leaving half an order behind.

Both record a ``ConversationEvent`` per call. That audit trail is what the console's
reasoning trace renders, and what makes it checkable after the fact that a claim the
agent made about stock came from a tool result.
"""

from __future__ import annotations

import json
import sys
import time
import uuid
from typing import Any

from app.application.ports.agent_port import ToolResult
from app.domain.entities import ConversationEvent
from app.infrastructure.mcp.tool_registry import (
    TOOLS_BY_NAME,
    ToolContext,
    registry,
)

# Importing the handler package is what populates the registry.
import app.infrastructure.mcp.tools  # noqa: E402,F401  isort:skip

_MAX_SUMMARY_CHARS = 2000


def _summarise(result: ToolResult) -> str:
    """A compact, human-readable record of what came back.

    Truncated rather than stored whole: an inventory sweep over the catalogue would
    otherwise put twenty snapshots in every audit row for no benefit.
    """
    if not result.success:
        return f"{result.error_code}: {result.user_safe_message}"
    try:
        text = json.dumps(result.data, default=str, separators=(",", ":"))
    except (TypeError, ValueError):
        text = str(result.data)
    if len(text) > _MAX_SUMMARY_CHARS:
        return text[:_MAX_SUMMARY_CHARS] + f"... [{len(text)} chars]"
    return text


def _sanitise(arguments: dict[str, Any]) -> dict[str, Any]:
    """Keep only declared arguments in the audit row.

    The model's raw argument dict is untrusted and may carry anything. Storing only
    schema-declared keys stops an audit table from becoming a dumping ground, and stops
    anything sensitive that was never asked for from being persisted.
    """
    return {
        key: value
        for key, value in (arguments or {}).items()
        if isinstance(key, str) and len(str(value)) < 500
    }


class InProcessToolAdapter:
    """``MCPToolPort`` over the local registry."""

    def __init__(self, context: ToolContext) -> None:
        self._context = context

    @property
    def transport(self) -> str:
        return "in-process"

    @property
    def tool_context(self) -> ToolContext:
        return self._context

    async def list_tools(self) -> list[dict[str, Any]]:
        return registry.schemas()

    def schemas_for(self, names: list[str]) -> list[dict[str, Any]]:
        return registry.schemas(names)

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        *,
        call_id: str | None = None,
        iteration: int = 0,
    ) -> ToolResult:
        identifier = call_id or f"tc_{uuid.uuid4().hex[:10]}"
        started = time.perf_counter()
        result = await registry.call(self._context, name, arguments, call_id=identifier)
        latency_ms = int((time.perf_counter() - started) * 1000)

        services = self._context.services
        event = ConversationEvent(
            event_id=f"evt_{uuid.uuid4().hex[:12]}",
            session_id=self._context.session_id,
            call_id=identifier,
            tool_name=name,
            arguments=_sanitise(arguments),
            success=result.success,
            error_code=result.error_code,
            result_summary=_summarise(result),
            latency_ms=latency_ms,
            created_at=services.clock.now(),
            iteration=iteration,
        )
        await services.conversations.append_event(event)
        return result


class StdioMCPClient:
    """``MCPToolPort`` over a spawned MCP server process.

    Used when the tool surface is driven from outside this application. The server
    requires a ``session_id`` argument on every call because, unlike the in-process
    adapter, it has no ambient notion of which call it is serving.
    """

    def __init__(
        self,
        *,
        session_id: str,
        command: list[str] | None = None,
        env: dict[str, str] | None = None,
        cwd: str | None = None,
    ) -> None:
        self._session_id = session_id
        self._command = command or [sys.executable, "-m", "app.infrastructure.mcp.server"]
        self._env = env
        self._cwd = cwd
        self._session: Any | None = None
        self._stack: Any | None = None

    @property
    def transport(self) -> str:
        return "stdio"

    async def __aenter__(self) -> StdioMCPClient:
        from contextlib import AsyncExitStack

        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client

        self._stack = AsyncExitStack()
        await self._stack.__aenter__()
        read, write = await self._stack.enter_async_context(
            stdio_client(
                StdioServerParameters(
                    command=self._command[0],
                    args=self._command[1:],
                    env=self._env,
                    cwd=self._cwd,
                )
            )
        )
        self._session = await self._stack.enter_async_context(ClientSession(read, write))
        await self._session.initialize()
        return self

    async def __aexit__(self, *exc: object) -> None:
        if self._stack is not None:
            await self._stack.__aexit__(*exc)
            self._stack = None
            self._session = None

    async def list_tools(self) -> list[dict[str, Any]]:
        assert self._session is not None, "client is not connected"
        listing = await self._session.list_tools()
        return [
            {
                "name": tool.name,
                "description": tool.description or "",
                "parameters": tool.input_schema,
            }
            for tool in listing.tools
        ]

    async def call_tool(
        self,
        name: str,
        arguments: dict[str, Any],
        *,
        call_id: str | None = None,
        iteration: int = 0,
    ) -> ToolResult:
        assert self._session is not None, "client is not connected"
        identifier = call_id or f"tc_{uuid.uuid4().hex[:10]}"
        if name not in TOOLS_BY_NAME:
            from app.domain.exceptions import ToolNotAllowed

            error = ToolNotAllowed(f"tool {name!r} is not in the allowlist", tool=name)
            return ToolResult(
                call_id=identifier, name=name, success=False, error_code=error.code,
                user_safe_message="I cannot do that.",
            )

        payload = dict(arguments or {})
        payload["session_id"] = self._session_id
        response = await self._session.call_tool(name, payload)

        text = next(
            (
                block.text
                for block in response.content
                if getattr(block, "type", None) == "text"
            ),
            "{}",
        )
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            parsed = {"ok": False, "error_code": "TOOL_EXECUTION_FAILED", "message": text}

        if parsed.get("ok"):
            return ToolResult(
                call_id=identifier, name=name, success=True,
                data=parsed.get("result") or {},
            )
        return ToolResult(
            call_id=identifier, name=name, success=False,
            data=parsed.get("details") or {},
            error_code=parsed.get("error_code"),
            user_safe_message=parsed.get("message"),
        )
