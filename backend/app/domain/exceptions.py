"""Domain and application errors.

Each carries a stable ``code`` that the API maps to an HTTP status in one place
(``app/api/errors.py``) and that MCP tool handlers return verbatim to the agent. Domain
code never imports HTTP status constants.

``user_safe_message`` is deliberately part of the contract: when a tool fails, the
agent needs something true it can say to the retailer. Without it, models invent a
reassuring fiction -- which in this domain means telling a retailer an order was placed
when it was not.
"""

from __future__ import annotations

from typing import Any


class MaricoError(Exception):
    code = "INTERNAL_ERROR"
    http_status = 500
    user_safe_message = "Something went wrong on our side. I could not complete that just now."

    def __init__(self, message: str | None = None, **details: Any) -> None:
        super().__init__(message or self.__class__.__doc__ or self.code)
        self.message = message or self.code
        self.details = details

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "details": self.details,
            "user_safe_message": self.user_safe_message,
        }


# --- retailer / eligibility ---------------------------------------------------
class RetailerNotFound(MaricoError):
    code = "RETAILER_NOT_FOUND"
    http_status = 404
    user_safe_message = "I could not find that retailer's record."


class RetailerNotCallable(MaricoError):
    """Do_Not_Call_Flag is Yes. Three retailers in the dataset: R001, R025, R082."""

    code = "RETAILER_NOT_CALLABLE"
    http_status = 409
    user_safe_message = "This retailer has asked not to be contacted."


class IdentityNotConfirmed(MaricoError):
    """Guards Call_Scenarios CS15: the person who answered may not be the retailer."""

    code = "IDENTITY_NOT_CONFIRMED"
    http_status = 409
    user_safe_message = (
        "I need to confirm I am speaking with the right person before discussing "
        "account details."
    )


# --- catalogue / units --------------------------------------------------------
class ProductNotFound(MaricoError):
    code = "PRODUCT_NOT_FOUND"
    http_status = 404
    user_safe_message = "I could not find that product in our catalogue."


class AmbiguousProduct(MaricoError):
    """More than one SKU matches. Never resolved by guessing (CS12)."""

    code = "AMBIGUOUS_PRODUCT"
    http_status = 409
    user_safe_message = "That product comes in more than one pack size. Which one would you like?"


class AmbiguousQuantity(MaricoError):
    """Vague quantity such as "a few more than last time" (CS11)."""

    code = "AMBIGUOUS_QUANTITY"
    http_status = 409
    user_safe_message = "How many units would you like exactly?"


class UndefinedUnitConversion(MaricoError):
    """Boxes/cartons/cases have no configuration anywhere in the dataset (CS07)."""

    code = "UNDEFINED_UNIT_CONVERSION"
    http_status = 409
    user_safe_message = (
        "I do not have the pack configuration for that unit. How many individual "
        "units would that be?"
    )


class OutOfQuota(MaricoError):
    """Every model in the chain has recently refused on quota.

    Raised without making a request, so the turn degrades to the deterministic agent
    at once instead of paying for three round trips that will fail the same way.
    """

    code = "OUT_OF_QUOTA"
    status_code = 503
    user_safe_message = "Ek minute, line thodi slow hai."


class LineNotInOrder(MaricoError):
    """"Make it 15" aimed at a product the order does not contain.

    Distinct from InvalidQuantity on purpose: the quantity is fine, there is simply
    nothing to change. The agent has to add the line instead, and it cannot work that
    out from an error that tells it the number was wrong.
    """

    code = "LINE_NOT_IN_ORDER"
    http_status = 409
    user_safe_message = "That product is not in this order yet."


class InvalidQuantity(MaricoError):
    code = "INVALID_QUANTITY"
    http_status = 400
    user_safe_message = "That quantity does not look valid. Could you repeat it?"


class MOQNotSatisfied(MaricoError):
    code = "MOQ_NOT_SATISFIED"
    http_status = 409
    user_safe_message = "That is below the minimum order quantity for this product."


# --- inventory ----------------------------------------------------------------
class InsufficientStock(MaricoError):
    code = "INSUFFICIENT_STOCK"
    http_status = 409
    user_safe_message = "Your distributor does not have that many units right now."


class ProductOutOfStock(MaricoError):
    code = "PRODUCT_OUT_OF_STOCK"
    http_status = 409
    user_safe_message = "That product is out of stock at your distributor at the moment."


class InventoryUnavailable(MaricoError):
    """Lookup failed or the snapshot is too stale to rely on. Must never be reported
    to the retailer as availability."""

    code = "INVENTORY_UNAVAILABLE"
    http_status = 503
    user_safe_message = "I cannot confirm stock availability right now."


# --- orders -------------------------------------------------------------------
class OrderNotFound(MaricoError):
    code = "ORDER_NOT_FOUND"
    http_status = 404
    user_safe_message = "I could not find that order."


class OrderNotMutable(MaricoError):
    code = "ORDER_NOT_MUTABLE"
    http_status = 409
    user_safe_message = "That order has already been placed and cannot be changed."


class ConfirmationRequired(MaricoError):
    """No confirmation event exists for the current snapshot hash."""

    code = "CONFIRMATION_REQUIRED"
    http_status = 409
    user_safe_message = "Let me read the order back to you and take your confirmation first."


class ConfirmationStale(MaricoError):
    """A confirmation exists but the cart changed since (CS04, CS17)."""

    code = "CONFIRMATION_STALE"
    http_status = 409
    user_safe_message = (
        "The order changed after you confirmed it. Let me read out the updated order "
        "and take your confirmation again."
    )


class EmptyOrder(MaricoError):
    code = "EMPTY_ORDER"
    http_status = 409
    user_safe_message = "There is nothing in the order yet."


class OrderSubmissionFailed(MaricoError):
    code = "ORDER_SUBMISSION_FAILED"
    http_status = 502
    user_safe_message = (
        "I could not place the order just now, so it has not been placed. "
        "I will have someone follow up with you."
    )


class PriceOverrideRejected(MaricoError):
    """Guards Call_Scenarios CS08: the agent has no authority to alter price."""

    code = "PRICE_OVERRIDE_REJECTED"
    http_status = 403
    user_safe_message = (
        "I am not able to change pricing or offer an extra discount. I can have your "
        "sales representative discuss it with you."
    )


# --- conversation / session ---------------------------------------------------
class SessionNotFound(MaricoError):
    code = "SESSION_NOT_FOUND"
    http_status = 404
    user_safe_message = "That call session is no longer active."


class SessionNotActive(MaricoError):
    code = "SESSION_NOT_ACTIVE"
    http_status = 409
    user_safe_message = "This call has already ended."


class IllegalStateTransition(MaricoError):
    code = "ILLEGAL_STATE_TRANSITION"
    http_status = 409


# --- agent / tooling ----------------------------------------------------------
class ToolNotAllowed(MaricoError):
    """The model asked for a tool that is not in the allowlist for the current state."""

    code = "TOOL_NOT_ALLOWED"
    http_status = 403


class ToolArgumentInvalid(MaricoError):
    code = "TOOL_ARGUMENT_INVALID"
    http_status = 400


class ToolExecutionFailed(MaricoError):
    code = "TOOL_EXECUTION_FAILED"
    http_status = 502


class AgentIterationLimitReached(MaricoError):
    code = "AGENT_ITERATION_LIMIT"
    http_status = 409
    user_safe_message = (
        "I am having trouble completing that. Let me have a colleague call you back."
    )


class AgentUnavailable(MaricoError):
    code = "AGENT_UNAVAILABLE"
    http_status = 503
    user_safe_message = "I am having a technical problem. May I have someone call you back?"


# --- import -------------------------------------------------------------------
class WorkbookValidationError(MaricoError):
    code = "WORKBOOK_VALIDATION_ERROR"
    http_status = 400
