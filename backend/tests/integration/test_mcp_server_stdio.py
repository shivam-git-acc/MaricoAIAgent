"""The MCP server as a separate process, over a real stdio transport.

The in-process adapter is what the application uses, so this suite exists to prove the
other half of the claim: that the tool surface is a genuine MCP server any host can
connect to, not an internal registry with MCP vocabulary sprinkled on it.

The server is spawned with the test database in its environment and talked to with the
official client, so the schemas, the handshake and the serialisation are all exercised
for real. Each test pays a process spawn, so the suite is deliberately small -- the
behaviour of individual tools is covered in ``test_mcp_tools.py``, which does not.
"""

from __future__ import annotations

import json
import os

import pytest

from app.config import get_settings
from app.infrastructure.mcp.client import StdioMCPClient
from app.infrastructure.mcp.tool_registry import TOOLS_BY_NAME

pytestmark = pytest.mark.usefixtures("imported")

SETTINGS = get_settings()
BACKEND_ROOT = str(__import__("pathlib").Path(__file__).resolve().parents[2])


def _server_env() -> dict[str, str]:
    """Point the spawned server at the test database.

    The server reads its own configuration, which is the point: it is independently
    runnable. Overriding DATABASE_URL here is the only coupling the test needs.
    """
    env = dict(os.environ)
    env["DATABASE_URL"] = SETTINGS.test_database_url
    env["LOG_LEVEL"] = "WARNING"
    env["PYTHONPATH"] = BACKEND_ROOT
    return env


@pytest.fixture
async def stdio_session(services, call_session_factory, session):
    """A committed call session the separate process can actually see.

    Committed, not flushed: the server connects over its own pool, so an uncommitted
    row would be invisible to it.
    """
    conversation = await call_session_factory(session_id="sess_stdio")
    await session.commit()
    return conversation


async def test_server_lists_exactly_the_allowlist(stdio_session):
    async with StdioMCPClient(
        session_id=stdio_session.session_id, env=_server_env(), cwd=BACKEND_ROOT
    ) as client:
        tools = await client.list_tools()

    assert len(tools) == 18
    assert {tool["name"] for tool in tools} == set(TOOLS_BY_NAME)
    # Every tool must demand a session id: the server has no ambient call context, and
    # a tool that could run without one would be acting on an unidentified retailer.
    for tool in tools:
        assert "session_id" in tool["parameters"]["required"], tool["name"]


async def test_server_exposes_no_escape_hatches(stdio_session):
    """No SQL, shell, filesystem or generic HTTP tool, by name or by argument."""
    async with StdioMCPClient(
        session_id=stdio_session.session_id, env=_server_env(), cwd=BACKEND_ROOT
    ) as client:
        tools = await client.list_tools()

    blob = json.dumps(tools).lower()
    for forbidden in ("sql", "query_database", "shell", "exec", "read_file", "fetch_url"):
        assert forbidden not in blob, f"tool surface mentions {forbidden!r}"


async def test_read_tool_round_trips_over_stdio(stdio_session):
    async with StdioMCPClient(
        session_id=stdio_session.session_id, env=_server_env(), cwd=BACKEND_ROOT
    ) as client:
        result = await client.call_tool("check_inventory", {"sku_ids": ["P002", "P006"]})

    assert result.success, result.user_safe_message
    items = {item["sku_id"]: item for item in result.data["items"]}
    assert items["P006"]["stock_status"] == "OUT_OF_STOCK"
    assert items["P002"]["available_units"] > 0


async def test_write_tool_commits_in_its_own_transaction(stdio_session, services, session):
    """A standalone host has no request boundary, so each call commits on its own."""
    async with StdioMCPClient(
        session_id=stdio_session.session_id, env=_server_env(), cwd=BACKEND_ROOT
    ) as client:
        result = await client.call_tool(
            "record_market_insight",
            {"note": "competitor running a free-case scheme", "category": "COMPETITOR"},
        )

    assert result.success, result.user_safe_message
    await session.rollback()          # discard our own view, then read it back fresh
    insights = await services.insights.list()
    assert [insight.note for insight in insights] == [
        "competitor running a free-case scheme"
    ]


async def test_unknown_session_is_refused(services, session, call_session_factory):
    await call_session_factory(session_id="sess_real")
    await session.commit()

    async with StdioMCPClient(
        session_id="sess_does_not_exist", env=_server_env(), cwd=BACKEND_ROOT
    ) as client:
        result = await client.call_tool("get_retailer_context", {})

    assert not result.success
    assert result.error_code == "SESSION_NOT_FOUND"


async def test_tool_outside_the_allowlist_never_reaches_the_server(stdio_session):
    async with StdioMCPClient(
        session_id=stdio_session.session_id, env=_server_env(), cwd=BACKEND_ROOT
    ) as client:
        result = await client.call_tool("run_sql", {"query": "select 1"})

    assert not result.success
    assert result.error_code == "TOOL_NOT_ALLOWED"
