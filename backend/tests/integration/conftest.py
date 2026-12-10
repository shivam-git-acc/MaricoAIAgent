"""Integration fixtures: a real PostgreSQL schema, loaded from the real workbook.

Runs against ``TEST_DATABASE_URL`` (marico_sales_test), never the development database.
The schema is created once per session and the imported master data is loaded once;
transactional tables are truncated between tests so each starts clean without paying
the import cost again.

Skips cleanly when Postgres is unreachable, so the unit suite still runs anywhere.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.clock import FrozenClock
from app.config import get_settings
from app.infrastructure.db.models import Base
from tests.conftest import DATA_AS_OF, NOW

SETTINGS = get_settings()

# Tables the application writes. Truncated between tests; master data is left alone.
TRANSACTIONAL_TABLES = (
    "order_items", "order_confirmations", "orders", "conversation_events",
    "conversation_messages", "conversation_sessions", "callback_tasks",
    "escalations", "market_insights", "dnc_audit",
)


def _database_available() -> bool:
    async def probe() -> bool:
        engine = create_async_engine(SETTINGS.test_database_url)
        try:
            async with engine.connect() as connection:
                await connection.execute(text("SELECT 1"))
            return True
        except Exception:
            return False
        finally:
            await engine.dispose()

    try:
        return asyncio.run(probe())
    except Exception:
        return False


DB_AVAILABLE = _database_available()
pytestmark = pytest.mark.skipif(
    not DB_AVAILABLE,
    reason=f"test database unreachable at {SETTINGS.test_database_url.split('@')[-1]}",
)


@pytest_asyncio.fixture(scope="session")
async def engine():
    engine = create_async_engine(SETTINGS.test_database_url, pool_pre_ping=True)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.drop_all)
        await connection.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture(scope="session")
async def imported(engine) -> None:
    """Load the real workbook once. The tests then assert against actual values --
    R043's out-of-stock SKUs, R001's DNC flag -- rather than against invented ones."""
    from app.infrastructure.importers.workbook_importer import import_workbook

    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        report = await import_workbook(session, SETTINGS.workbook_path)
        await session.commit()
    assert report.ok, f"workbook import rejected rows: {report.rejections}"
    assert report.row_counts["Retailer_Master"] == 100


@pytest_asyncio.fixture
async def session(engine, imported) -> AsyncIterator[AsyncSession]:
    factory = async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
    async with factory() as session:
        yield session
        await session.rollback()
    async with factory() as cleanup:
        await cleanup.execute(
            text(f"TRUNCATE {', '.join(TRANSACTIONAL_TABLES)} CASCADE")
        )
        await cleanup.commit()


@pytest.fixture
def frozen_clock() -> FrozenClock:
    """Pinned to the dataset's own today so stock snapshots read as fresh."""
    return FrozenClock(now=NOW, as_of=DATA_AS_OF)


@pytest.fixture
def services(session: AsyncSession, frozen_clock: FrozenClock):
    """The wired service graph, built the same way the API builds it."""
    from app.container import build_services

    return build_services(session, clock=frozen_clock, settings=SETTINGS)


@pytest_asyncio.fixture
async def call_session_factory(services):
    """Create a real conversation session.

    Orders carry a foreign key to ``conversation_sessions``, deliberately: an order
    that exists without the call that produced it has no audit trail back to the
    retailer's consent. Tests therefore open a real session rather than passing a
    bare string.
    """
    from app.domain.entities import ConversationSession
    from app.domain.enums import ConversationStatus, Language

    async def make(
        session_id: str = "sess_test",
        retailer_id: str = "R043",
        distributor_id: str = "D005",
        *,
        identity_confirmed: bool = True,
        language: Language = Language.HINDI,
    ) -> ConversationSession:
        now = services.clock.now()
        return await services.conversations.save_session(ConversationSession(
            session_id=session_id,
            retailer_id=retailer_id,
            distributor_id=distributor_id,
            status=ConversationStatus.ACTIVE,
            preferred_language=language,
            active_language=language,
            identity_confirmed=identity_confirmed,
            created_at=now,
            updated_at=now,
        ))

    return make


@pytest_asyncio.fixture
async def client(session, services):
    """The real app over this test's transaction, with a key-free agent.

    The same wiring the API uses in production, with only the session, the service
    graph and the agent overridden -- so a route tested here is the route that ships,
    not a re-implementation of it.
    """
    from httpx import ASGITransport, AsyncClient

    from app.api import deps
    from app.infrastructure.agents.mock_agent import MockAgent
    from app.main import create_app

    app = create_app()
    app.dependency_overrides[deps.get_session] = lambda: session
    app.dependency_overrides[deps.get_services] = lambda: services
    app.dependency_overrides[deps.get_agent] = lambda: MockAgent()

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as http:
        yield http
