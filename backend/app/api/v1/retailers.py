"""Retailer selection and context.

The list endpoint returns the do-not-call flag unconditionally, and that is a product
decision rather than an oversight: the console must be able to show the operator why a
retailer cannot be called, and a flag the UI cannot see is a flag the UI will
accidentally work around.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Query

from app.api.deps import ServicesDep
from app.api.v1.schemas import (
    RecommendationResponse,
    RetailerListItem,
    RetailerListResponse,
)

router = APIRouter(tags=["retailers"])


@router.get("/retailers", response_model=RetailerListResponse)
async def list_retailers(
    services: ServicesDep,
    query: Annotated[str | None, Query(max_length=120)] = None,
    language: Annotated[str | None, Query(max_length=32)] = None,
    city: Annotated[str | None, Query(max_length=120)] = None,
    callable_only: Annotated[bool, Query()] = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> RetailerListResponse:
    # Every filter is pushed into the query. Filtering a page in Python would quietly
    # return fewer rows than asked for and make the total wrong.
    rows = await services.retailer_repository.search(
        query=query, language=language, city=city,
        include_dnc=not callable_only, limit=limit, offset=offset,
    )
    total = await services.retailer_repository.count(
        query=query, language=language, city=city, include_dnc=not callable_only
    )

    items: list[RetailerListItem] = []
    for retailer, preferences in rows:
        do_not_call = bool(preferences and preferences.do_not_call)
        items.append(RetailerListItem(
            retailer_id=retailer.retailer_id,
            name=retailer.name,
            city=retailer.city,
            state=retailer.state,
            preferred_language=retailer.preferred_language.value,
            distributor_id=retailer.distributor_id,
            outlet_type=retailer.outlet_type,
            segment=retailer.segment,
            do_not_call=do_not_call,
            preferred_calling_window=(
                str(preferences.preferred_calling_window)
                if preferences and preferences.preferred_calling_window else None
            ),
            typical_order_value_inr=(
                preferences.typical_order_value_inr if preferences else None
            ),
            purchase_frequency_days=(
                preferences.purchase_frequency_days if preferences else None
            ),
        ))

    return RetailerListResponse(items=items, total=total)


@router.get("/retailers/{retailer_id}/context")
async def retailer_context(retailer_id: str, services: ServicesDep) -> dict[str, Any]:
    """Full retailer context for the operator console.

    ``disclose=True`` here, unlike in the agent's context: this is the operator's own
    screen, and the CS15 gate governs what the *agent* may say on a call, not what a
    Marico employee may see about an account they are calling.
    """
    context = await services.retailer_context.get(retailer_id)
    eligibility = context.eligibility
    return {
        "retailer_id": retailer_id,
        "profile": context.profile_dict(disclose=True),
        "purchase_summary": context.purchase_summary(disclose=True, limit=20),
        "reorder_due_count": context.reorder_due_count,
        "as_of_date": services.clock.as_of().isoformat(),
        "call_priority": await services.retailer_context.call_priority(context),
        "eligibility": {
            "callable": eligibility.callable,
            "blocking_reason": eligibility.blocking_reason,
            "warnings": list(eligibility.warnings),
            "within_calling_window": eligibility.within_calling_window,
        },
        "recent_orders": [
            await services.orders.to_dict(order)
            for order in await services.order_repository.for_retailer(retailer_id, limit=5)
        ],
    }


@router.get(
    "/retailers/{retailer_id}/recommendations", response_model=RecommendationResponse
)
async def recommendations(
    retailer_id: str,
    services: ServicesDep,
    limit: Annotated[int | None, Query(ge=1, le=10)] = None,
) -> RecommendationResponse:
    as_of = services.clock.as_of()
    context = await services.retailer_context.get(retailer_id)
    items = await services.recommendations.for_retailer(context, limit=limit)

    # The same suppression the agent's briefing applies, applied here for the same
    # reason: a panel that lists a product the agent will not pitch is telling the
    # operator something untrue about the next call.
    resting = await services.suggestion_memory.suppressed(retailer_id, as_of=as_of)
    products = await services.catalog.get_many(sorted(resting))
    return RecommendationResponse(
        retailer_id=retailer_id,
        as_of_date=as_of.isoformat(),
        recommendations=[
            item.to_dict() for item in items if item.sku_id not in resting
        ],
        resting=[
            {
                "sku_id": sku_id,
                "product_name": (
                    product.display_name if (product := products.get(sku_id)) else sku_id
                ),
                "days_until_eligible": days,
            }
            for sku_id, days in sorted(resting.items(), key=lambda pair: pair[1])
        ],
    )
