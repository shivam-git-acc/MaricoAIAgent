"""The FastAPI application.

One process, four layers, and a health check that actually checks something: it opens a
database connection and names the agent provider in use, so an operator about to run a
demo can see in one request whether the system will work and whether it is talking to a
real model or the deterministic fallback.
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from collections.abc import AsyncIterator

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.deps import get_agent
from app.api.errors import register_error_handlers
from app.api.v1.router import api_router
from app.api.v1.schemas import HealthResponse
from app.config import get_settings
from app.infrastructure.db.session import check_database, dispose_engine
from app.infrastructure.mcp.tool_registry import TOOL_SPECS

logger = logging.getLogger("marico")

DESCRIPTION = """\
An AI telecalling agent for Marico General Trade retailers.

Business rules are enforced in application services, not in the prompt. The agent
reaches the system through sixteen allowlisted tools; see `GET /api/v1/tools` for the
complete surface. Notably absent from it: anything that sets a price, and anything that
confirms an order on the retailer's behalf.
"""


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    logging.basicConfig(
        level=settings.log_level.upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    agent = get_agent()
    logger.info(
        "marico api starting: agent=%s, data as-of %s, voice=%s",
        agent.provider_name, settings.data_as_of_date.isoformat(), settings.voice_mode,
    )
    if note := getattr(agent, "note", None):
        logger.warning("agent fallback in use: %s", note)
    yield
    await dispose_engine()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="Marico AI Sales Agent",
        description=DESCRIPTION,
        version="0.1.0",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["*"],
    )

    register_error_handlers(app)
    app.include_router(api_router)

    @app.get("/health", response_model=HealthResponse, tags=["ops"])
    async def health(agent=Depends(get_agent)) -> HealthResponse:
        """Liveness plus the two facts that decide whether a demo will work.

        The database is genuinely connected to rather than assumed, because a health
        check that cannot fail tells you nothing. The agent arrives as a dependency so
        this reports the agent the app is actually serving, not the one configuration
        asks for -- the two differ wherever the agent is injected.
        """
        database_ok = await check_database()
        return HealthResponse(
            status="ok" if database_ok else "degraded",
            database="ok" if database_ok else "unreachable",
            agent_provider=agent.provider_name,
            agent_model=getattr(agent, "model", None),
            agent_note=getattr(agent, "note", None),
            data_as_of_date=settings.data_as_of_date.isoformat(),
            voice_mode=settings.voice_mode,
            tool_count=len(TOOL_SPECS),
            agent_quota=(
                report() if callable(report := getattr(agent, "quota_report", None))
                else []
            ),
        )

    return app


app = create_app()
