"""Conversation session, messages and the tool-call audit event.

The session carries two pieces of state that the foundation pack does not model but
the Call_Scenarios sheet requires:

``identity_confirmed``  CS15. Somebody other than the retailer may answer. Until
                        identity is affirmed, no purchase history, preferred brand or
                        past-order detail may leave the system. Enforced by withholding
                        the data from the agent's context *and* by withholding the tools
                        -- not by asking the model nicely.

``active_language``     CS05. The retailer's stored preference opens the call, but they
                        may switch mid-call. The session tracks the language actually in
                        use, so a switch survives into later turns.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from app.domain.enums import CallOutcome, ConversationStatus, Language, Speaker


@dataclass(frozen=True, slots=True)
class ConversationMessage:
    message_id: str
    session_id: str
    speaker: Speaker
    content: str
    created_at: dt.datetime
    language: Language | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class ConversationEvent:
    """One tool call, for audit and for the console's reasoning trace.

    Arguments are stored sanitised. The trace is what lets a reviewer see that the
    agent's claims came from a tool result rather than from the model's imagination.
    """

    event_id: str
    session_id: str
    call_id: str
    tool_name: str
    arguments: dict[str, Any]
    success: bool
    error_code: str | None
    result_summary: str
    latency_ms: int
    created_at: dt.datetime
    iteration: int = 0


@dataclass(slots=True)
class ConversationSession:
    session_id: str
    retailer_id: str
    distributor_id: str
    status: ConversationStatus = ConversationStatus.CREATED
    channel: str = "CHAT"
    preferred_language: Language = Language.HINDI
    active_language: Language = Language.HINDI
    identity_confirmed: bool = False
    current_order_id: str | None = None
    outcome: CallOutcome | None = None
    pending_clarification: str | None = None
    # The SKU the outstanding question is about, when there is one. A retailer who
    # answers "13 kar do" is answering about *that* product; without this the only
    # available referent is the cart, and a bare quantity lands on the wrong line.
    pending_subject_sku: str | None = None
    # What the agent has already put to this retailer, and what they turned down.
    # Kept on the session rather than inferred from the transcript: the agent sees a
    # bounded window of recent messages, so on a long call the words in which a
    # product was refused scroll out of view while the refusal itself still stands.
    # A declined SKU is filtered out of the recommendations before the agent ever
    # sees it, which is why it cannot be pitched twice however long the call runs.
    offered_skus: list[str] = field(default_factory=list)
    declined_skus: list[str] = field(default_factory=list)
    created_at: dt.datetime | None = None
    updated_at: dt.datetime | None = None
    ended_at: dt.datetime | None = None
    dnc_override_reason: str | None = None

    @property
    def is_active(self) -> bool:
        return not self.status.is_terminal

    @property
    def may_disclose_account_data(self) -> bool:
        """The single gate for retailer-specific data leaving the system (CS15)."""
        return self.identity_confirmed

    def confirm_identity(self, *, now: dt.datetime) -> None:
        self.identity_confirmed = True
        self.updated_at = now

    def switch_language(self, language: Language, *, now: dt.datetime) -> bool:
        """Returns True if this was an actual change, so the turn can be logged."""
        if language == self.active_language:
            return False
        self.active_language = language
        self.updated_at = now
        return True

    def set_pending_clarification(
        self,
        question: str | None,
        *,
        now: dt.datetime,
        subject_sku: str | None = None,
    ) -> None:
        self.pending_clarification = question
        if question is None:
            self.pending_subject_sku = None
        elif subject_sku is not None:
            self.pending_subject_sku = subject_sku
        self.updated_at = now

    def set_pending_subject(self, sku_id: str | None, *, now: dt.datetime) -> None:
        """Record, or clear, the product the conversation is currently about."""
        self.pending_subject_sku = sku_id
        self.updated_at = now

    # --- what has already been put to them --------------------------------
    def record_offer(self, sku_ids: Iterable[str], *, now: dt.datetime) -> None:
        """Note products the agent has just suggested."""
        for sku_id in sku_ids:
            if sku_id and sku_id not in self.offered_skus:
                self.offered_skus.append(sku_id)
                self.updated_at = now

    def record_decline(self, sku_ids: Iterable[str], *, now: dt.datetime) -> None:
        """Note products the retailer has turned down. They are not offered again."""
        for sku_id in sku_ids:
            if sku_id and sku_id not in self.declined_skus:
                self.declined_skus.append(sku_id)
                self.updated_at = now

    @property
    def open_offers(self) -> list[str]:
        """Suggestions made and neither bought nor refused yet."""
        return [sku for sku in self.offered_skus if sku not in self.declined_skus]
