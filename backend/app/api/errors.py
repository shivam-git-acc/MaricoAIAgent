"""One place that decides what a domain failure looks like over HTTP.

Mapping here rather than at each call site has two benefits. Status codes stay
consistent -- every stock conflict is a 409, wherever it is raised -- and the stable
error code the frontend switches on is guaranteed to be present, because it comes from
the exception itself rather than from a string a route author happened to write.

Nothing in a response body is a stack trace or a SQL fragment. ``user_safe_message`` is
what a retailer could be told; ``detail`` carries the developer-facing text, and an
unexpected exception contributes neither.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.domain.exceptions import MaricoError

logger = logging.getLogger("marico.api")

# Starlette renamed this constant; read whichever name this version exposes so the
# module neither warns on a new version nor breaks on an older one.
UNPROCESSABLE = getattr(
    status, "HTTP_422_UNPROCESSABLE_CONTENT", None
) or status.HTTP_422_UNPROCESSABLE_ENTITY

_STATUS_BY_CODE: dict[str, int] = {
    # Missing things.
    "RETAILER_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "PRODUCT_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "ORDER_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    "SESSION_NOT_FOUND": status.HTTP_404_NOT_FOUND,

    # The request was understood and refused on business grounds. 409 rather than 400
    # because nothing about the request was malformed -- the world is in a state that
    # does not permit it, and the client may well succeed after re-reading.
    "RETAILER_NOT_CALLABLE": status.HTTP_409_CONFLICT,
    "ORDER_NOT_MUTABLE": status.HTTP_409_CONFLICT,
    "CONFIRMATION_REQUIRED": status.HTTP_409_CONFLICT,
    "CONFIRMATION_STALE": status.HTTP_409_CONFLICT,
    "INSUFFICIENT_STOCK": status.HTTP_409_CONFLICT,
    "PRODUCT_OUT_OF_STOCK": status.HTTP_409_CONFLICT,
    "INVENTORY_UNAVAILABLE": status.HTTP_409_CONFLICT,
    "ILLEGAL_STATE_TRANSITION": status.HTTP_409_CONFLICT,
    "SESSION_NOT_ACTIVE": status.HTTP_409_CONFLICT,
    "EMPTY_ORDER": status.HTTP_409_CONFLICT,
    "MOQ_NOT_SATISFIED": status.HTTP_409_CONFLICT,
    "ORDER_SUBMISSION_FAILED": status.HTTP_409_CONFLICT,

    # The request needs more from the retailer before it can be acted on.
    "AMBIGUOUS_PRODUCT": status.HTTP_400_BAD_REQUEST,
    "AMBIGUOUS_QUANTITY": status.HTTP_400_BAD_REQUEST,
    "QUANTITY_NEEDS_HISTORY": status.HTTP_400_BAD_REQUEST,
    "UNDEFINED_UNIT_CONVERSION": status.HTTP_400_BAD_REQUEST,
    "INVALID_QUANTITY": status.HTTP_400_BAD_REQUEST,
    "LINE_NOT_IN_ORDER": status.HTTP_409_CONFLICT,
    "MULTIPLE_QUANTITIES_STATED": status.HTTP_409_CONFLICT,
    "TOOL_ARGUMENT_INVALID": status.HTTP_400_BAD_REQUEST,

    # Not permitted, as opposed to not possible.
    "IDENTITY_NOT_CONFIRMED": status.HTTP_403_FORBIDDEN,
    "PRICE_OVERRIDE_REJECTED": status.HTTP_403_FORBIDDEN,
    "TOOL_NOT_ALLOWED": status.HTTP_403_FORBIDDEN,

    # Upstream.
    "AGENT_UNAVAILABLE": status.HTTP_503_SERVICE_UNAVAILABLE,
    "AGENT_ITERATION_LIMIT": status.HTTP_503_SERVICE_UNAVAILABLE,
}

DEFAULT_STATUS = status.HTTP_500_INTERNAL_SERVER_ERROR


def status_for(error: MaricoError) -> int:
    return _STATUS_BY_CODE.get(error.code, DEFAULT_STATUS)


def error_body(error: MaricoError) -> dict[str, Any]:
    return {
        "error": {
            "code": error.code,
            "message": error.user_safe_message,
            "detail": str(error),
            "details": {
                key: value for key, value in (error.details or {}).items()
                if _is_jsonable(value)
            },
        }
    }


def _is_jsonable(value: Any) -> bool:
    return isinstance(value, (str, int, float, bool, type(None), list, dict))


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(MaricoError)
    async def _marico_error(_request: Request, error: MaricoError) -> JSONResponse:
        http_status = status_for(error)
        if http_status >= status.HTTP_500_INTERNAL_SERVER_ERROR:
            # An unmapped domain error reaching here means the mapping is incomplete.
            logger.error("unmapped domain error %s: %s", error.code, error)
        return JSONResponse(status_code=http_status, content=error_body(error))

    @app.exception_handler(RequestValidationError)
    async def _validation_error(
        _request: Request, error: RequestValidationError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=UNPROCESSABLE,
            content={
                "error": {
                    "code": "REQUEST_INVALID",
                    "message": "That request was not valid.",
                    "details": {"fields": _field_errors(error)},
                }
            },
        )

    @app.exception_handler(Exception)
    async def _unexpected(_request: Request, error: Exception) -> JSONResponse:
        # Logged in full, reported as nothing. A stack trace in a response body is an
        # information leak, and the API contract says so explicitly.
        logger.exception("unhandled error: %s", error.__class__.__name__)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "error": {
                    "code": "INTERNAL_ERROR",
                    "message": "Something went wrong on our side.",
                }
            },
        )


def _field_errors(error: RequestValidationError) -> list[dict[str, Any]]:
    return [
        {
            "field": ".".join(str(part) for part in item.get("loc", ())[1:]),
            "message": item.get("msg", ""),
        }
        for item in error.errors()
    ]
