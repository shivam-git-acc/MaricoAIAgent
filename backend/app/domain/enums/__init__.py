"""Domain enumerations."""

from app.domain.enums.conversation import ConversationStatus, Speaker
from app.domain.enums.language import Language
from app.domain.enums.opportunity import OpportunityType, ReasonCode
from app.domain.enums.order import OrderStatus
from app.domain.enums.outcomes import CallOutcome, EscalationReason
from app.domain.enums.stock import StockStatus

__all__ = [
    "CallOutcome",
    "ConversationStatus",
    "EscalationReason",
    "Language",
    "OpportunityType",
    "OrderStatus",
    "ReasonCode",
    "Speaker",
    "StockStatus",
]
