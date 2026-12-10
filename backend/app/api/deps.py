"""Request-scoped wiring.

One database session per request, and therefore one transaction per request: a turn
that fails part-way leaves nothing behind. The agent is built once for the process
because it holds no per-request state and, for the Gemini adapter, a client worth
reusing.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from functools import lru_cache
from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ports.agent_port import AgentPort
from app.application.services.conversation_service import ConversationService
from app.clock import Clock, SystemClock
from app.config import Settings, get_settings
from app.container import Services, build_agent, build_services
from app.infrastructure.db.session import session_scope


async def get_session() -> AsyncIterator[AsyncSession]:
    async with session_scope() as session:
        yield session


def get_clock(settings: Annotated[Settings, Depends(get_settings)]) -> Clock:
    return SystemClock(settings)


@lru_cache(maxsize=1)
def get_agent() -> AgentPort:
    """One agent for the process.

    Cached rather than rebuilt per request: constructing a provider client on every
    call would add latency to a conversation that is already waiting on a model.
    """
    return build_agent(get_settings())


def get_services(
    session: Annotated[AsyncSession, Depends(get_session)],
    clock: Annotated[Clock, Depends(get_clock)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> Services:
    return build_services(session, clock=clock, settings=settings)


def get_conversation_service(
    services: Annotated[Services, Depends(get_services)],
    agent: Annotated[AgentPort, Depends(get_agent)],
) -> ConversationService:
    return ConversationService(services, agent)


SessionDep = Annotated[AsyncSession, Depends(get_session)]
ServicesDep = Annotated[Services, Depends(get_services)]
SettingsDep = Annotated[Settings, Depends(get_settings)]
AgentDep = Annotated[AgentPort, Depends(get_agent)]
ConversationDep = Annotated[ConversationService, Depends(get_conversation_service)]
