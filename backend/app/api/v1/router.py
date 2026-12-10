"""The v1 router."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.v1 import ops, orders, products, retailers, sessions, speech

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(retailers.router)
api_router.include_router(products.router)
api_router.include_router(sessions.router)
api_router.include_router(orders.router)
api_router.include_router(ops.router)
api_router.include_router(speech.router)
