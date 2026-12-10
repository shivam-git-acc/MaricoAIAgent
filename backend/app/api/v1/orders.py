"""Draft order operations.

The confirm endpoint is the interesting one. ``retailer_confirmed: true`` from the
frontend is necessary but nowhere near sufficient: the body must also carry the
``snapshot_hash`` of the exact order that was read back, and the service re-checks that
hash against the order's current content. A console that has drifted, or a replayed
request, gets 409 CONFIRMATION_STALE rather than a confirmed order.

That is the API contract's "do not trust a frontend flag alone", implemented as a thing
the frontend cannot fake rather than as a policy it is asked to respect.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Query, status

from app.api.deps import ServicesDep
from app.api.v1.schemas import AddItemRequest, ConfirmOrderRequest, UpdateItemRequest
from app.application.services.order_service import LineChange
from app.domain.exceptions import ConfirmationRequired
from app.domain.rules.quantity_parser import parse_quantity

router = APIRouter(tags=["orders"])


def _line_change_body(change: LineChange, order_payload: dict[str, Any]) -> dict[str, Any]:
    body: dict[str, Any] = {
        "applied": change.ok,
        "order": order_payload,
    }
    if change.ok and change.line is not None:
        body["line"] = {
            "sku_id": change.line.sku_id,
            "display_name": change.line.display_name,
            "quantity_units": change.line.quantity_units,
            "selling_unit": change.line.selling_unit,
            "unit_price_inr": change.line.unit_price.to_display(),
            "line_total_inr": change.line.line_total.to_display(),
            "conversion_note": change.conversion_note,
        }
        return body

    # A refusal is a 200 carrying a question, not an error: the caller asked a valid
    # question and the answer is "not without deciding something first".
    body["reason_code"] = change.error_code
    body["question"] = change.question or change.message
    if change.candidates:
        body["candidates"] = list(change.candidates)
    if change.available_units is not None:
        body["available_units"] = change.available_units
    return body


@router.get("/orders/{order_id}")
async def get_order(
    order_id: str,
    services: ServicesDep,
    validate: Annotated[bool, Query()] = True,
) -> dict[str, Any]:
    order = await services.orders.get(order_id)
    return await services.orders.to_dict(order, include_validation=validate)


@router.post("/orders/{order_id}/items")
async def add_item(
    order_id: str, payload: AddItemRequest, services: ServicesDep
) -> dict[str, Any]:
    order = await services.orders.get(order_id)
    change = await services.orders.add_item(
        order,
        sku_id=payload.sku_id,
        product_text=payload.product_text,
        quantity=payload.quantity,
        unit=payload.unit,
        quantity_parse=(
            parse_quantity(payload.quantity_text) if payload.quantity_text else None
        ),
    )
    resulting = change.order or order
    return _line_change_body(change, await services.orders.to_dict(resulting))


@router.patch("/orders/{order_id}/items/{sku_id}")
async def update_item(
    order_id: str, sku_id: str, payload: UpdateItemRequest, services: ServicesDep
) -> dict[str, Any]:
    order = await services.orders.get(order_id)
    had_confirmation = order.has_valid_confirmation
    change = await services.orders.update_item(
        order, sku_id, payload.quantity, unit=payload.unit
    )
    resulting = change.order or order
    body = _line_change_body(change, await services.orders.to_dict(resulting))
    body["confirmation_invalidated"] = (
        had_confirmation and not resulting.has_valid_confirmation
    )
    return body


@router.delete("/orders/{order_id}/items/{sku_id}")
async def remove_item(
    order_id: str, sku_id: str, services: ServicesDep
) -> dict[str, Any]:
    order = await services.orders.get(order_id)
    had_confirmation = order.has_valid_confirmation
    updated = await services.orders.remove_item(order, sku_id)
    return {
        "applied": True,
        "order": await services.orders.to_dict(updated),
        "confirmation_invalidated": (
            had_confirmation and not updated.has_valid_confirmation
        ),
    }


@router.post("/orders/{order_id}/validate")
async def validate_order(order_id: str, services: ServicesDep) -> dict[str, Any]:
    """Re-check every line against current stock and MOQ.

    Quantities are never auto-reduced. Where a line no longer fits, the response says
    what is actually available and leaves the decision with the retailer.
    """
    order = await services.orders.get(order_id)
    validation = await services.orders.validate(order)
    return {
        "order_id": order_id,
        "ok": validation.ok,
        "blocking_codes": list(validation.blocking_codes),
        "lines": [
            {
                "sku_id": line.sku_id,
                "ok": line.ok,
                "error_code": line.error_code,
                "message": line.message,
                "available_units": line.available_units,
                "stock_status": line.stock_status.value,
                "requires_retailer_decision": not line.ok,
            }
            for line in validation.lines
        ],
        "as_of_date": services.clock.as_of().isoformat(),
    }


@router.post("/orders/{order_id}/readback")
async def readback(order_id: str, services: ServicesDep) -> dict[str, Any]:
    """Freeze the read-back snapshot and return what to read out.

    Separate from confirm on purpose: the hash returned here is what the retailer is
    agreeing to, and confirm will not accept any other.
    """
    order = await services.orders.get(order_id)
    request = await services.orders.request_confirmation(order)
    return request.to_dict()


@router.post("/orders/{order_id}/confirm")
async def confirm_order(
    order_id: str, payload: ConfirmOrderRequest, services: ServicesDep
) -> dict[str, Any]:
    order = await services.orders.get(order_id)

    if not payload.retailer_confirmed:
        raise ConfirmationRequired(
            "the retailer has not confirmed this order",
            order_id=order_id,
        )

    confirmed = await services.orders.confirm(
        order,
        snapshot_hash=payload.snapshot_hash,
        confirmed_text=payload.confirmed_text,
    )
    return await services.orders.to_dict(confirmed, include_validation=True)


@router.post("/orders/{order_id}/submit", status_code=status.HTTP_201_CREATED)
async def submit_order(
    order_id: str,
    services: ServicesDep,
    idempotency_key: Annotated[str | None, Query(max_length=64)] = None,
) -> dict[str, Any]:
    order = await services.orders.get(order_id)
    submitted, result = await services.orders.submit(
        order, idempotency_key=idempotency_key
    )
    return {
        "order_id": submitted.order_id,
        "status": submitted.status.value,
        "external_order_id": result.external_order_id,
        "order": await services.orders.to_dict(submitted),
        "oms_record": services.orders.oms_payload(submitted),
    }


@router.get("/orders/{order_id}/oms-record")
async def oms_record(order_id: str, services: ServicesDep) -> dict[str, Any]:
    """The structured order record, as a distributor OMS would receive it."""
    order = await services.orders.get(order_id)
    return services.orders.oms_payload(order)
