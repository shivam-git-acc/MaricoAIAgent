"""Scenario fixtures: a whole call, end to end.

Reuses the integration fixtures, so these run against real PostgreSQL loaded from the
real workbook. The agent is the deterministic MockAgent by default, which is the point:
every behaviour the challenge grades is verified without an API key, so the suite is
green on a machine with no credentials and a live demo survives the model API being
down.

The same nineteen scenarios can be re-run against the live model as a
*conversation-quality* check -- not a gate, since a model's phrasing is a judgement
rather than an assertion:

    MARICO_SCENARIO_AGENT=gemini .venv/bin/python -m pytest tests/scenarios -q

The run is paced to ``MARICO_SCENARIO_RPM`` requests per minute (default 12, under the
Gemini free tier's 15) because without it the suite simply measures the quota: every
turn past the first minute's allowance comes back 429, and a run of thirteen tests
reports eleven failures that say nothing about conversation quality. Raise it on a paid
key.

A failure there means the model phrased or sequenced something in a way the mock does
not, and is worth reading rather than fixing by loosening the assertion. The business
invariants cannot fail differently between the two: they are enforced below the agent,
not by it.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any

import pytest

from app.application.services.conversation_service import ConversationService
from app.config import get_settings
from app.domain.enums import ConversationStatus, Language
from app.infrastructure.agents.mock_agent import MockAgent

from tests.integration.conftest import *  # noqa: F401,F403  (db, services, clock)


@dataclass
class Caller:
    """A scripted retailer on the other end of the line."""

    service: ConversationService
    services: Any
    session_id: str | None = None
    turns: list[Any] = field(default_factory=list)

    async def start(self, retailer_id: str, **kwargs: Any):
        opening = await self.service.start_call(retailer_id, **kwargs)
        self.session_id = opening.session.session_id
        self.turns.append(opening.greeting)
        return opening

    async def says(self, utterance: str, *, language: Language | None = None):
        assert self.session_id is not None, "start a call first"
        outcome = await self.service.handle_message(
            self.session_id, utterance, language=language
        )
        self.turns.append(outcome)
        return outcome

    async def declines_the_suggestions(self, limit: int = 5):
        """Say no until the agent has nothing left to suggest and reads the order back.

        The assortment gate in ``ToolPolicy`` withholds the read-back while any ranked
        product has still not been put to the retailer, so the number of "no"s between
        a cart and a read-back is however many suggestions the ranking produced. Tests
        about read-backs, amendments and confirmation should not have to know that
        number -- it is a property of the retailer's data, not of what they are
        testing.
        """
        still_selling = {
            ConversationStatus.ACTIVE,
            ConversationStatus.AWAITING_CLARIFICATION,
        }
        for _ in range(limit):
            if (await self.session()).status not in still_selling:
                break
            outcome = await self.says("nahi, wo nahi chahiye")
            if (await self.session()).status not in still_selling:
                return outcome
        return self.last

    @property
    def last(self):
        return self.turns[-1]

    @property
    def transcript_text(self) -> str:
        return " ".join(turn.reply_text for turn in self.turns)

    def tools_called(self) -> list[str]:
        return [
            result.name
            for turn in self.turns
            for result in turn.tool_results
        ]

    async def order(self):
        """The call's draft order, re-read from the database."""
        assert self.session_id is not None
        return await self.services.order_repository.active_draft_for_session(
            self.session_id
        )

    async def session(self):
        assert self.session_id is not None
        return await self.services.conversations.get_session(self.session_id)

    async def context(self):
        """The bounded snapshot the agent would be given for the next turn."""
        from app.application.orchestration.context_builder import ContextBuilder

        return await ContextBuilder(self.services).build(await self.session())

    async def trace(self) -> list[dict[str, Any]]:
        assert self.session_id is not None
        return await self.service.tool_trace(self.session_id)


@pytest.fixture(scope="session")
def agent():
    """The deterministic agent, unless ``MARICO_SCENARIO_AGENT`` asks for a provider.

    Session-scoped when it is a live provider so one HTTP client serves the whole run,
    and so a missing key is reported once rather than nineteen times.
    """
    requested = os.environ.get("MARICO_SCENARIO_AGENT", "mock").strip().lower()
    if requested in {"", "mock", "none"}:
        return MockAgent()

    settings = get_settings()
    if requested in {"gemini", "google"}:
        if not settings.gemini_api_key:
            pytest.skip("MARICO_SCENARIO_AGENT=gemini but GEMINI_API_KEY is not set")
        from app.infrastructure.agents.llm_agent import GeminiAgent

        return _Paced(GeminiAgent(
            api_key=settings.gemini_api_key,
            model=settings.llm_model,
            max_tool_iterations=settings.max_tool_iterations,
            # One attempt: a retry inside the agent is a second request against the
            # same quota, and the pacing below can only account for requests it sees.
            attempts=1,
            # No fallback: a scenario run that quietly answered with the mock would
            # report the mock's conversation quality as the model's.
            fallback=_NoFallback(),
        ))

    raise pytest.UsageError(f"unknown MARICO_SCENARIO_AGENT {requested!r}")


class _Paced:
    """Holds a live agent to a request rate, by waiting rather than by failing.

    A free-tier key allows fifteen requests a minute. One scenario turn is one request
    (a tool round trip is another), so an unpaced suite spends its allowance in the
    first few tests and reads the rest as quota errors. Waiting is slow and honest;
    the alternative is a run whose failures all mean the same uninteresting thing.
    """

    def __init__(self, inner: Any) -> None:
        self._inner = inner
        rpm = float(os.environ.get("MARICO_SCENARIO_RPM", "12") or 12)
        self._interval = 60.0 / rpm if rpm > 0 else 0.0
        self._next_at = 0.0

    @property
    def provider_name(self) -> str:
        return self._inner.provider_name

    @property
    def model(self) -> str:
        return self._inner.model

    async def process_turn(self, context: Any) -> Any:
        import asyncio
        import time

        if self._interval:
            wait = self._next_at - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            self._next_at = time.monotonic() + self._interval
        return await self._inner.process_turn(context)


class _NoFallback:
    """Stands in for the fallback agent during a live scenario run, and refuses."""

    @property
    def provider_name(self) -> str:
        return "none"

    async def process_turn(self, context: Any) -> Any:
        raise AssertionError(
            "the model API did not answer; a live scenario run does not fall back"
        )


@pytest.fixture
def caller(services, agent) -> Caller:
    return Caller(service=ConversationService(services, agent), services=services)
