"""Operational views: outcomes other than an order, and the health check."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Query

from app.api.deps import AgentDep, ServicesDep, SettingsDep
from app.api.v1.schemas import HealthResponse
from app.infrastructure.db.session import check_database
from app.infrastructure.mcp.tool_registry import TOOL_SPECS

router = APIRouter(tags=["ops"])


@router.get("/callbacks")
async def callbacks(
    services: ServicesDep, limit: Annotated[int, Query(ge=1, le=200)] = 50
) -> dict[str, Any]:
    tasks = await services.callbacks.list(limit=limit)
    return {
        "items": [
            {
                "task_id": task.task_id,
                "retailer_id": task.retailer_id,
                "session_id": task.session_id,
                "requested_time": (
                    task.requested_time.isoformat() if task.requested_time else None
                ),
                "requested_window_raw": task.requested_window_raw,
                "note": task.note,
                "status": task.status,
                "created_at": task.created_at.isoformat() if task.created_at else None,
            }
            for task in tasks
        ]
    }


@router.get("/escalations")
async def escalations(
    services: ServicesDep, limit: Annotated[int, Query(ge=1, le=200)] = 50
) -> dict[str, Any]:
    items = await services.escalations.list(limit=limit)
    return {
        "items": [
            {
                "escalation_id": item.escalation_id,
                "retailer_id": item.retailer_id,
                "session_id": item.session_id,
                "reason": item.reason.value,
                "summary": item.summary,
                "context_snapshot": item.context_snapshot,
                "status": item.status,
                "created_at": item.created_at.isoformat() if item.created_at else None,
            }
            for item in items
        ]
    }


@router.get("/insights")
async def insights(
    services: ServicesDep, limit: Annotated[int, Query(ge=1, le=200)] = 50
) -> dict[str, Any]:
    items = await services.insights.list(limit=limit)
    return {
        "items": [
            {
                "insight_id": item.insight_id,
                "retailer_id": item.retailer_id,
                "session_id": item.session_id,
                "category": item.category,
                "note": item.note,
                "mentioned_brands": list(item.mentioned_brands),
                "created_at": item.created_at.isoformat() if item.created_at else None,
            }
            for item in items
        ]
    }


@router.get("/orders")
async def recent_orders(
    services: ServicesDep, limit: Annotated[int, Query(ge=1, le=200)] = 50
) -> dict[str, Any]:
    orders = await services.order_repository.recent(limit=limit)
    return {
        "items": [await services.orders.to_dict(order) for order in orders]
    }


@router.get("/tools")
async def tools() -> dict[str, Any]:
    """The agent's entire capability surface, for inspection.

    Published because the most useful thing a reviewer can know about an agent is the
    exact list of what it is able to do -- and that nothing on the list reads the
    database directly or sets a price.
    """
    return {
        "count": len(TOOL_SPECS),
        "tools": [
            {
                "name": spec.name,
                "description": spec.description,
                "writes": spec.writes,
                "requires_identity": spec.requires_identity,
                "allowed_states": sorted(
                    state.value for state in spec.allowed_states
                ) or ["any"],
                "parameters": sorted(spec.parameters["properties"]),
            }
            for spec in TOOL_SPECS
        ],
    }
