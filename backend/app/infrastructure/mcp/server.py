"""The Marico MCP server, runnable on its own.

    python -m app.infrastructure.mcp.server

Exposes the same sixteen tools the in-process adapter does, over stdio, so the tool
surface can be driven by any MCP host. Each tool gains one argument the in-process path
does not need -- ``session_id`` -- because a standalone server has no ambient call
context: it must be told which call it is serving, and it opens its own database
session and transaction per call.

What this server does not expose matters as much as what it does. There is no SQL tool,
no shell, no file read, no generic HTTP fetch. A host connecting here can sell to a
retailer and record an outcome; it cannot read the database, and it cannot set a price.
"""

from __future__ import annotations

import json
import logging
from typing import Any

import mcp.types as types
from mcp.server.lowlevel.server import Server, ServerRequestContext

from app.config import get_settings
from app.container import build_services
from app.domain.exceptions import MaricoError, SessionNotFound
from app.infrastructure.db.session import dispose_engine, session_scope
from app.infrastructure.mcp.tool_registry import TOOL_SPECS, ToolContext, registry

import app.infrastructure.mcp.tools  # noqa: F401  importing registers the handlers

logger = logging.getLogger("marico.mcp")

SERVER_NAME = "marico-sales-agent"
SERVER_VERSION = "0.1.0"

INSTRUCTIONS = """\
Tools for an AI telecalling agent selling Marico products to General Trade retailers.

Every call needs a session_id for an existing call session. Business rules -- stock,
MOQ, unit conversion, confirmation, do-not-call -- are enforced inside these tools, not
by you. A tool that refuses is giving you information: read its message and ask the
retailer, rather than working around it.

There is no tool that sets a price and no tool that confirms an order on the retailer's
behalf. Both are deliberate.
"""

_SESSION_ARGUMENT = {
    "type": "string",
    "description": "The id of the call session this tool call belongs to.",
}


def _input_schema(spec: Any) -> dict[str, Any]:
    schema = json.loads(json.dumps(spec.parameters))   # cheap, safe deep copy
    schema["properties"]["session_id"] = _SESSION_ARGUMENT
    schema["required"] = [*schema.get("required", []), "session_id"]
    return schema


def tool_descriptors() -> list[types.Tool]:
    return [
        types.Tool(
            name=spec.name,
            description=spec.description,
            input_schema=_input_schema(spec),
            annotations=types.ToolAnnotations(
                read_only_hint=not spec.writes,
                destructive_hint=False,
                # A write tool is not idempotent: calling add_order_item twice adds
                # twice. Saying so stops a host from retrying one on a timeout.
                idempotent_hint=not spec.writes,
                open_world_hint=False,
            ),
        )
        for spec in TOOL_SPECS
    ]


def _text_result(payload: dict[str, Any], *, is_error: bool = False) -> types.CallToolResult:
    return types.CallToolResult(
        content=[
            types.TextContent(
                type="text", text=json.dumps(payload, default=str, ensure_ascii=False)
            )
        ],
        is_error=is_error,
    )


async def _on_list_tools(
    _context: ServerRequestContext[Any], _params: types.PaginatedRequestParams | None
) -> types.ListToolsResult:
    return types.ListToolsResult(tools=tool_descriptors())


async def _on_call_tool(
    _context: ServerRequestContext[Any], params: types.CallToolRequestParams
) -> types.CallToolResult:
    arguments = dict(params.arguments or {})
    session_id = arguments.pop("session_id", None)
    if not session_id:
        return _text_result(
            {
                "ok": False,
                "error_code": "TOOL_ARGUMENT_INVALID",
                "message": "session_id is required.",
            },
            is_error=True,
        )

    # One transaction per tool call: a standalone host has no request boundary to
    # borrow, so the commit boundary is the call itself.
    async with session_scope() as db_session:
        services = build_services(db_session)
        conversation = await services.conversations.get_session(str(session_id))
        if conversation is None:
            error = SessionNotFound(f"no session {session_id!r}", session_id=session_id)
            return _text_result(
                {
                    "ok": False,
                    "error_code": error.code,
                    "message": error.user_safe_message,
                },
                is_error=True,
            )

        context = ToolContext(services=services, session=conversation)
        result = await registry.call(
            context, params.name, arguments, call_id=f"mcp_{str(session_id)[-8:]}"
        )
        return _text_result(result.for_model(), is_error=not result.success)


def _schema_for(name: str) -> dict[str, Any] | None:
    """Let the SDK validate arguments against the declared schema before dispatch.

    A second line of defence only: the registry revalidates every argument, because the
    in-process adapter does not pass through this server at all.
    """
    spec = next((candidate for candidate in TOOL_SPECS if candidate.name == name), None)
    return _input_schema(spec) if spec is not None else None


def build_server() -> Server[Any]:
    return Server(
        SERVER_NAME,
        version=SERVER_VERSION,
        instructions=INSTRUCTIONS,
        on_list_tools=_on_list_tools,
        on_call_tool=_on_call_tool,
        get_tool_input_schema=_schema_for,
    )


async def serve() -> None:
    from mcp.server.stdio import stdio_server

    settings = get_settings()
    # Logs go to stderr: stdout is the protocol channel and anything written there
    # corrupts the stream.
    logging.basicConfig(level=settings.log_level.upper())
    logger.info(
        "marico mcp server starting: %d tools, data as-of %s",
        len(TOOL_SPECS),
        settings.data_as_of_date.isoformat(),
    )
    server = build_server()
    try:
        async with stdio_server() as (read, write):
            await server.run(read, write, server.create_initialization_options())
    finally:
        await dispose_engine()


def main() -> None:
    import anyio

    try:
        anyio.run(serve)
    except KeyboardInterrupt:          # the normal way to stop a stdio server
        pass
    except MaricoError as error:       # never exit with a traceback on stdout
        logger.error("mcp server stopped: %s", error)
        raise SystemExit(1) from error


if __name__ == "__main__":
    main()
