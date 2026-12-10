from __future__ import annotations

from enum import StrEnum


class CallOutcome(StrEnum):
    """How a call ended. Every session must resolve to exactly one of these, including
    the ones that produce no order -- a refusal or a captured market insight is a
    legitimate outcome, not a failure."""

    ORDER_SUBMITTED = "ORDER_SUBMITTED"
    NO_ORDER_REFUSED = "NO_ORDER_REFUSED"
    CALLBACK_SCHEDULED = "CALLBACK_SCHEDULED"
    ESCALATED = "ESCALATED"
    DNC_REQUESTED = "DNC_REQUESTED"
    WRONG_RETAILER = "WRONG_RETAILER"
    INSIGHT_CAPTURED = "INSIGHT_CAPTURED"
    BLOCKED_DNC = "BLOCKED_DNC"
    ABANDONED = "ABANDONED"


class EscalationReason(StrEnum):
    """Why a human is needed. Maps onto Call_Scenarios CS06, CS08, CS10, CS18."""

    PREVIOUS_ORDER_COMPLAINT = "PREVIOUS_ORDER_COMPLAINT"
    DISCOUNT_REQUEST = "DISCOUNT_REQUEST"
    HUMAN_REQUESTED = "HUMAN_REQUESTED"
    PRODUCT_QUALITY_COMPLAINT = "PRODUCT_QUALITY_COMPLAINT"
    UNRESOLVED_QUERY = "UNRESOLVED_QUERY"
    AGENT_UNCERTAIN = "AGENT_UNCERTAIN"
    SYSTEM_FAILURE = "SYSTEM_FAILURE"
