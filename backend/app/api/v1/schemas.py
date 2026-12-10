"""Request and response bodies.

Requests are modelled strictly: unknown fields are rejected rather than ignored, so a
frontend that sends ``price`` or ``unit_price`` gets a 422 instead of having it quietly
dropped. Responses are mostly passed through from the service layer, which already
produces presentation dictionaries -- re-declaring every field here would add a second
place to keep in step for no safety gained.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.domain.enums import CallOutcome, EscalationReason


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- requests ------------------------------------------------------------------
class StartSessionRequest(StrictModel):
    retailer_id: str = Field(min_length=1, max_length=16)
    channel: str = Field(default="CHAT", max_length=16)
    language: str | None = Field(default=None, max_length=32)
    override_reason: str | None = Field(
        default=None,
        max_length=500,
        description=(
            "Required to open a call to a do-not-call retailer. Recorded on the "
            "session; such a session is never represented as a real call."
        ),
    )


class MessageRequest(StrictModel):
    text: str = Field(min_length=0, max_length=4000)
    language: str | None = Field(default=None, max_length=32)


class AddItemRequest(StrictModel):
    """Note what is absent: there is no price field.

    The agent and the console both buy at the catalogue billing price. A request body
    that could carry a price would make the invariant a matter of validation rather
    than of structure.
    """

    sku_id: str | None = Field(default=None, max_length=16)
    product_text: str | None = Field(default=None, max_length=300)
    quantity: int | None = Field(default=None, ge=1, le=100_000)
    unit: str | None = Field(default=None, max_length=32)
    quantity_text: str | None = Field(default=None, max_length=300)


class UpdateItemRequest(StrictModel):
    quantity: int = Field(ge=1, le=100_000)
    unit: str | None = Field(default=None, max_length=32)


class ConfirmOrderRequest(StrictModel):
    retailer_confirmed: bool
    snapshot_hash: str = Field(
        min_length=8, max_length=64,
        description=(
            "The hash of the exact order the retailer was read back. Required, so a "
            "confirmation cannot be applied to an order that has since changed."
        ),
    )
    confirmed_text: str | None = Field(default=None, max_length=1000)


class CallbackRequest(StrictModel):
    requested_time_text: str | None = Field(default=None, max_length=300)
    note: str = Field(default="", max_length=1000)


class EscalationRequest(StrictModel):
    reason: EscalationReason
    summary: str = Field(min_length=1, max_length=2000)


class InsightRequest(StrictModel):
    note: str = Field(min_length=1, max_length=2000)
    category: str = Field(default="GENERAL", max_length=64)
    mentioned_brands: list[str] = Field(default_factory=list, max_length=20)


class DncRequest(StrictModel):
    do_not_call: bool
    note: str = Field(default="", max_length=1000)


class EndCallRequest(StrictModel):
    outcome: CallOutcome = CallOutcome.ABANDONED


class SpeechToTextRequest(StrictModel):
    audio_base64: str = Field(min_length=1)
    language: str = Field(max_length=32)
    mime_type: str = Field(default="audio/webm", max_length=64)


class TextToSpeechRequest(StrictModel):
    text: str = Field(min_length=1, max_length=2000)
    language: str = Field(max_length=32)


# --- responses -----------------------------------------------------------------
class RetailerListItem(BaseModel):
    retailer_id: str
    name: str
    city: str
    state: str
    preferred_language: str
    distributor_id: str
    outlet_type: str
    segment: str
    do_not_call: bool
    preferred_calling_window: str | None = None
    typical_order_value_inr: int | None = None
    purchase_frequency_days: int | None = None


class RetailerListResponse(BaseModel):
    items: list[RetailerListItem]
    total: int


class ProductItem(BaseModel):
    sku_id: str
    brand: str
    product_name: str
    pack_size: str
    display_name: str
    category: str
    selling_unit: str
    mrp_inr: str
    billing_price_inr: str
    moq_units: int


class ProductListResponse(BaseModel):
    items: list[ProductItem]
    total: int


class RecommendationResponse(BaseModel):
    retailer_id: str
    as_of_date: str
    recommendations: list[dict[str, Any]]
    resting: list[dict[str, Any]] = []
    """Products held out of the ranking by a refusal on an earlier call.

    Reported rather than simply omitted. An operator who expects to see Livon here and
    does not has found a bug as far as they can tell; "declined twice, back in 34 days"
    is a rule they can act on, and a reason to call about something else.
    """


class SessionResponse(BaseModel):
    session_id: str
    retailer_id: str
    distributor_id: str
    status: str
    channel: str
    preferred_language: str
    active_language: str
    identity_confirmed: bool
    outcome: str | None = None
    current_order_id: str | None = None
    dnc_override_reason: str | None = None


class StartSessionResponse(BaseModel):
    session: SessionResponse
    initial_message: str | None
    retailer_profile: dict[str, Any]
    call_priority: dict[str, Any]
    turn: dict[str, Any]


class TurnResponse(BaseModel):
    """One conversational turn, and everything the console needs to redraw.

    ``tool_trace`` is here deliberately. It is what lets an operator -- or an assessor
    -- see that a stock figure the agent quoted came from a tool result rather than
    from the model, which is the difference between a demo and a claim.
    """

    message: dict[str, Any] | None
    session: SessionResponse
    draft_order: dict[str, Any] | None
    needs_confirmation: bool
    consent_signal: str
    iterations: int
    hit_iteration_limit: bool
    language_switched: bool
    status_refusal: str | None
    tool_trace: list[dict[str, Any]]


class HealthResponse(BaseModel):
    status: str
    database: str
    agent_provider: str
    # The model actually serving the call, when one is. A demo operator needs to see
    # which of the two agents is live without reading the logs.
    agent_model: str | None = None
    agent_note: str | None = None
    data_as_of_date: str
    voice_mode: str
    tool_count: int
    # Requests spent per model since the process started, and any quota cooldown in
    # force. Empty for the deterministic agent, which has no quota to spend.
    agent_quota: list[dict[str, Any]] = []
