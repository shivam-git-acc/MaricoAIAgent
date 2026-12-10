"""Non-order call outcomes.

A call that produces no order is not a wasted call. Each of these is a persisted,
auditable business artefact, and each maps onto scenarios in the Call_Scenarios sheet.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass

from app.domain.enums import EscalationReason


@dataclass(frozen=True, slots=True)
class CallbackTask:
    """CS02 (busy, call after 5 PM) and CS10 (asked for a human)."""

    task_id: str
    retailer_id: str
    session_id: str
    requested_time: dt.datetime | None
    requested_window_raw: str | None
    note: str
    status: str
    created_at: dt.datetime


@dataclass(frozen=True, slots=True)
class Escalation:
    """CS06 (wrong previous delivery), CS08 (discount), CS10 (human), CS18 (unclear)."""

    escalation_id: str
    retailer_id: str
    session_id: str
    reason: EscalationReason
    summary: str
    context_snapshot: str
    status: str
    created_at: dt.datetime


@dataclass(frozen=True, slots=True)
class MarketInsight:
    """CS19: retailer is stocked up but mentions a competitor promotion.

    Not in the foundation pack's model. Added because a no-order call that surfaces
    competitor activity is commercially valuable, and discarding it would waste the
    only thing that call produced.
    """

    insight_id: str
    retailer_id: str
    session_id: str
    category: str
    note: str
    mentioned_brands: tuple[str, ...]
    created_at: dt.datetime


@dataclass(frozen=True, slots=True)
class DncAuditEntry:
    """CS16: the retailer asked never to be called again, so the flag is *written*.

    The foundation pack treats Do_Not_Call as read-only reference data. Honouring an
    opt-out spoken on the call requires writing it, and writing a suppression flag
    needs an audit trail.
    """

    entry_id: str
    retailer_id: str
    session_id: str | None
    previous_value: bool
    new_value: bool
    source: str
    note: str
    created_at: dt.datetime
