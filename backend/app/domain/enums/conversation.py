from __future__ import annotations

from enum import StrEnum


class ConversationStatus(StrEnum):
    """Session lifecycle. Transitions are validated by ConversationStateMachine;
    message text never sets state directly."""

    CREATED = "CREATED"
    IDENTIFYING = "IDENTIFYING"
    ACTIVE = "ACTIVE"
    AWAITING_CLARIFICATION = "AWAITING_CLARIFICATION"
    AWAITING_ORDER_CONFIRMATION = "AWAITING_ORDER_CONFIRMATION"
    CALLBACK_REQUESTED = "CALLBACK_REQUESTED"
    ESCALATION_REQUESTED = "ESCALATION_REQUESTED"
    COMPLETED = "COMPLETED"
    CANCELLED = "CANCELLED"
    BLOCKED = "BLOCKED"

    @property
    def is_terminal(self) -> bool:
        return self in {
            ConversationStatus.COMPLETED,
            ConversationStatus.CANCELLED,
            ConversationStatus.BLOCKED,
        }


class Speaker(StrEnum):
    RETAILER = "retailer"
    AGENT = "agent"
    SYSTEM = "system"
    TOOL = "tool"
