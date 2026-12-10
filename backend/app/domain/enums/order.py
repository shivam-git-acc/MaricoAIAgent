from __future__ import annotations

from enum import StrEnum


class OrderStatus(StrEnum):
    DRAFT = "DRAFT"
    PENDING_CONFIRMATION = "PENDING_CONFIRMATION"
    CONFIRMED = "CONFIRMED"
    SUBMITTED = "SUBMITTED"
    CANCELLED = "CANCELLED"
    REQUIRES_REVIEW = "REQUIRES_REVIEW"

    @property
    def is_mutable(self) -> bool:
        """Only a draft or a re-opened order may have its lines changed."""
        return self in {OrderStatus.DRAFT, OrderStatus.PENDING_CONFIRMATION}

    @property
    def is_final(self) -> bool:
        return self in {OrderStatus.SUBMITTED, OrderStatus.CANCELLED}
