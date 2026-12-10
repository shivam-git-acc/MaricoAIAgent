"""Composition root.

Concrete implementations are chosen here and nowhere else. Every service above this
line depends only on ports, which is what makes the agent provider, the speech
provider and the OMS adapter swappable by configuration rather than by edit.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ports.agent_port import AgentPort
from app.application.services.inventory_service import InventoryService
from app.application.services.order_service import OrderService
from app.application.services.outcome_services import (
    CallbackService,
    DncService,
    EscalationService,
    InsightService,
)
from app.application.services.product_catalog_service import ProductCatalogService
from app.application.services.recommendation_service import RecommendationService
from app.application.services.retailer_context_service import RetailerContextService
from app.clock import Clock, SystemClock
from app.config import Settings, get_settings
from app.infrastructure.db.repositories.suggestion_memory import (
    SqlSuggestionMemoryRepository,
)
from app.infrastructure.db.repositories.master_data import (
    SqlInventoryRepository,
    SqlProductRepository,
    SqlPurchaseHistoryRepository,
    SqlRetailerRepository,
)
from app.infrastructure.db.repositories.transactional import (
    LocalOrderSubmissionAdapter,
    SqlConversationRepository,
    SqlOrderRepository,
    SqlOutcomeRepository,
)


@dataclass(frozen=True, slots=True)
class Services:
    settings: Settings
    clock: Clock
    retailer_context: RetailerContextService
    catalog: ProductCatalogService
    inventory: InventoryService
    recommendations: RecommendationService
    orders: OrderService
    callbacks: CallbackService
    escalations: EscalationService
    insights: InsightService
    dnc: DncService
    conversations: SqlConversationRepository
    order_repository: SqlOrderRepository
    retailer_repository: SqlRetailerRepository
    # What this retailer has been offered and refused on *previous* calls. The
    # session carries the same memory within one call; this is what makes a refusal
    # outlive the call it happened in.
    suggestion_memory: SqlSuggestionMemoryRepository


def build_services(
    session: AsyncSession,
    *,
    clock: Clock | None = None,
    settings: Settings | None = None,
) -> Services:
    settings = settings or get_settings()
    clock = clock or SystemClock(settings)

    products = SqlProductRepository(session)
    retailers = SqlRetailerRepository(session, products)
    history = SqlPurchaseHistoryRepository(session)
    inventory_repo = SqlInventoryRepository(session)
    orders_repo = SqlOrderRepository(session)
    conversations = SqlConversationRepository(session)
    outcomes = SqlOutcomeRepository(session)
    suggestion_memory = SqlSuggestionMemoryRepository(session)

    catalog = ProductCatalogService(products)
    inventory = InventoryService(inventory_repo, clock, settings)
    submission = LocalOrderSubmissionAdapter(session, orders_repo)

    return Services(
        settings=settings,
        clock=clock,
        retailer_context=RetailerContextService(
            retailers, products, history, inventory_repo, clock
        ),
        catalog=catalog,
        inventory=inventory,
        recommendations=RecommendationService(
            products, history, inventory_repo, clock, settings
        ),
        orders=OrderService(orders_repo, catalog, inventory, submission, clock, settings),
        callbacks=CallbackService(outcomes, retailers, clock),
        escalations=EscalationService(outcomes, conversations, clock),
        insights=InsightService(outcomes, clock),
        dnc=DncService(retailers, clock),
        conversations=conversations,
        order_repository=orders_repo,
        retailer_repository=retailers,
        suggestion_memory=suggestion_memory,
    )


def build_agent(settings: Settings | None = None) -> AgentPort:
    """Select the agent provider.

    ``mock`` must always work with no key configured: it is both the test harness and
    the fallback that keeps a live demo running if the model API is unreachable.
    """
    settings = settings or get_settings()
    provider = settings.llm_provider

    if provider in {"mock", "", "none"}:
        from app.infrastructure.agents.mock_agent import MockAgent

        return MockAgent()

    if provider in {"gemini", "google"}:
        if not settings.gemini_api_key:
            from app.infrastructure.agents.mock_agent import MockAgent

            return MockAgent(
                note="GEMINI_API_KEY is not set; falling back to the deterministic agent"
            )
        from app.infrastructure.agents.llm_agent import GeminiAgent

        chain = settings.llm_model_chain
        return GeminiAgent(
            api_key=settings.gemini_api_key,
            model=chain[0],
            fallback_models=chain[1:],
            max_tool_iterations=settings.max_tool_iterations,
        )

    raise ValueError(
        f"unknown LLM_PROVIDER {provider!r}; expected 'mock' or 'gemini'"
    )
