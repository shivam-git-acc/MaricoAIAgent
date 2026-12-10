"""The agent's tool catalogue.

This is the complete set of things the model is able to do. There is no generic SQL
tool, no shell, no filesystem, no arbitrary HTTP -- the surface is sixteen named
operations, each with a typed schema, each delegating to exactly one application
service. Business rules live in those services, never here: a tool handler that
re-implemented a stock check would eventually disagree with the one at submission.

Two tools are absent on purpose:

* Nothing sets a price or applies a discount. The agent has no pricing authority, so
  the capability does not exist rather than being refused at runtime
  (Call_Scenarios CS08).
* Nothing confirms an order on the retailer's behalf. ``request_order_confirmation``
  produces a read-back; consent is captured from the retailer's own message by the
  orchestrator.

``submit_confirmed_order`` is reachable only in the CONFIRMED state and re-checks
consent and stock inside the service. The tool policy decides which subset of this
catalogue is even offered on a given turn.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from app.application.ports.agent_port import ToolResult
from app.container import Services
from app.domain.enums import CallOutcome, ConversationStatus, EscalationReason
from app.domain.entities import ConversationSession
from app.domain.exceptions import MaricoError

logger = logging.getLogger("marico.tools")

JsonSchema = dict[str, Any]


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str
    description: str
    parameters: JsonSchema
    writes: bool = False
    # Session states in which this tool may be offered. Empty means any active state.
    allowed_states: frozenset[ConversationStatus] = field(default_factory=frozenset)
    # Whether the tool may run before the person's identity has been confirmed.
    requires_identity: bool = True

    def to_schema(self) -> JsonSchema:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters,
        }


def _obj(properties: dict[str, Any], required: list[str] | None = None) -> JsonSchema:
    return {
        "type": "object",
        "properties": properties,
        "required": required or [],
        "additionalProperties": False,
    }


_STR = {"type": "string"}
_INT = {"type": "integer"}

ALL_STATES = frozenset()
EDITING_STATES = frozenset({
    ConversationStatus.ACTIVE,
    ConversationStatus.AWAITING_CLARIFICATION,
    ConversationStatus.AWAITING_ORDER_CONFIRMATION,
})

TOOL_SPECS: tuple[ToolSpec, ...] = (
    ToolSpec(
        name="confirm_retailer_identity",
        description=(
            "Record that the person on the call has confirmed they are from this "
            "outlet. Call this before discussing any account detail. Until it is "
            "called, purchase history and past orders are withheld."
        ),
        parameters=_obj({
            "confirmed": {"type": "boolean"},
            "stated_name": _STR,
        }, ["confirmed"]),
        writes=True,
        requires_identity=False,
    ),
    ToolSpec(
        name="get_retailer_context",
        description=(
            "Retailer profile, preferences, distributor mapping and a summary of what "
            "they regularly buy, with days since last order and reorder-due ratios. "
            "Purchase history describes what the retailer bought from the distributor; "
            "it does not reveal what is on their shelf today."
        ),
        parameters=_obj({}),
    ),
    ToolSpec(
        name="get_recommendations",
        description=(
            "Ranked replenishment, cross-sell and trade-up candidates for this "
            "retailer, each with reason codes, an explanation and current stock. Only "
            "in-stock candidates are returned. May return an empty list, which means "
            "there is nothing worth suggesting."
        ),
        parameters=_obj({"limit": _INT}),
    ),
    ToolSpec(
        name="search_products",
        description=(
            "Search the catalogue by product name, brand, category or pack size. Use "
            "this to resolve what a retailer asked for before adding anything: five "
            "product names exist in more than one pack size, so a name alone does not "
            "identify a SKU."
        ),
        parameters=_obj({
            "query": _STR, "brand": _STR, "category": _STR, "pack_size": _STR,
            "limit": _INT,
        }),
        requires_identity=False,
    ),
    ToolSpec(
        name="check_inventory",
        description=(
            "Stock for one or more SKUs at this retailer's own distributor. Returns "
            "available units, status and the snapshot date. Never state availability "
            "without calling this."
        ),
        parameters=_obj({
            "sku_ids": {"type": "array", "items": _STR},
        }, ["sku_ids"]),
    ),
    ToolSpec(
        name="get_draft_order",
        description="The current draft order with lines, totals and confirmation state.",
        parameters=_obj({}),
    ),
    ToolSpec(
        name="add_order_item",
        description=(
            "Add a product to the draft order. Give either sku_id, or product_text for "
            "the service to resolve. Quantity and unit are taken as the retailer said "
            "them -- for example quantity 10 with unit 'litre' -- and converted to the "
            "product's selling unit. If the request is ambiguous, or the unit has no "
            "defined conversion such as boxes, nothing is added and a question is "
            "returned for you to ask."
        ),
        parameters=_obj({
            "sku_id": _STR,
            "product_text": _STR,
            "quantity": _INT,
            "unit": _STR,
            "quantity_text": {
                "type": "string",
                "description": (
                    "The retailer's exact words for the quantity, when they were not a "
                    "plain number. Vague wording is rejected with a question rather "
                    "than guessed at."
                ),
            },
        }),
        writes=True,
        allowed_states=EDITING_STATES,
    ),
    ToolSpec(
        name="update_order_item",
        description=(
            "Set a draft line to an absolute quantity. 'Make it 15' means 15, not 15 "
            "more. This invalidates any confirmation already given, so the order must "
            "be read back again."
        ),
        parameters=_obj({"sku_id": _STR, "quantity": _INT, "unit": _STR},
                        ["sku_id", "quantity"]),
        writes=True,
        allowed_states=EDITING_STATES,
    ),
    ToolSpec(
        name="remove_order_item",
        description="Remove a line from the draft order.",
        parameters=_obj({"sku_id": _STR}, ["sku_id"]),
        writes=True,
        allowed_states=EDITING_STATES,
    ),
    ToolSpec(
        name="request_order_confirmation",
        description=(
            "Re-validate every line against current stock and freeze a read-back "
            "snapshot. Returns the exact lines and total to read aloud. Call this "
            "before asking the retailer to confirm. It does not place the order."
        ),
        parameters=_obj({}),
        writes=True,
        allowed_states=EDITING_STATES,
    ),
    ToolSpec(
        name="submit_confirmed_order",
        description=(
            "Place the order. Only call this after the retailer has explicitly agreed "
            "to the read-back you just gave them. Stock is re-checked and consent is "
            "re-verified against the exact order content; if either fails the order is "
            "not placed and you must say so."
        ),
        parameters=_obj({}),
        writes=True,
        allowed_states=frozenset({ConversationStatus.AWAITING_ORDER_CONFIRMATION}),
    ),
    ToolSpec(
        name="schedule_callback",
        description=(
            "Record that the retailer wants to be called back, with the time they "
            "asked for. Use this when they are busy or want to think about it. Stop "
            "selling once it is recorded."
        ),
        parameters=_obj({"requested_time_text": _STR, "note": _STR}),
        writes=True,
    ),
    ToolSpec(
        name="create_escalation",
        description=(
            "Create a task for a human sales representative. Use this for complaints "
            "about a previous order, requests for a discount you cannot give, an "
            "explicit request to speak to a person, or anything you cannot resolve. "
            "Never claim a human has already responded."
        ),
        parameters=_obj({
            "reason": {
                "type": "string",
                "enum": [reason.value for reason in EscalationReason],
            },
            "summary": _STR,
        }, ["reason", "summary"]),
        writes=True,
        requires_identity=False,
    ),
    ToolSpec(
        name="record_market_insight",
        description=(
            "Record something commercially useful the retailer mentioned when they are "
            "not ordering -- a competitor scheme, a demand shift, a pricing "
            "observation. Use it so a call without an order still returns something."
        ),
        parameters=_obj({
            "category": _STR, "note": _STR,
            "mentioned_brands": {"type": "array", "items": _STR},
        }, ["note"]),
        writes=True,
    ),
    ToolSpec(
        name="set_do_not_call",
        description=(
            "Record that this retailer does not want to be called again. Only use it "
            "when they ask to be removed from calling. A refusal to order this time, "
            "or a request to be called later, is NOT a do-not-call request."
        ),
        parameters=_obj({"note": _STR}),
        writes=True,
        requires_identity=False,
    ),
    ToolSpec(
        name="offer_product",
        description=(
            "Declare which product you are putting to the retailer in the line you are "
            "about to say, so the call remembers it. Call it whenever you name a "
            "product from the ranked list. Set asked_for_the_order to true if you are "
            "actually asking them to take it (\"bhej dun?\"), false if you are only "
            "mentioning it or asking how their stock of it is looking -- the "
            "difference decides what their next \"nahi\" means. Never guess a "
            "sku_id; use the one from the ranked list or a search result."
        ),
        parameters=_obj({
            "sku_id": _STR,
            "asked_for_the_order": {"type": "boolean"},
        }, ["sku_id"]),
        writes=True,
    ),
    ToolSpec(
        name="note_retailer_signal",
        description=(
            "Report what the retailer just told you, in whatever words they used. "
            "Call it on any turn where one of these is true -- it is how the call "
            "acts on their meaning rather than on their phrasing, in any language. "
            "has_stock_already: they said they are already stocked and do not need "
            "what was raised. wants_to_end_call: they asked to hang up now (not to be "
            "called later, which is schedule_callback, and not never again, which is "
            "set_do_not_call). not_the_retailer: wrong number, or the person who can "
            "order is not there. interest: whether they want to buy anything at all "
            "on this call."
        ),
        parameters=_obj({
            "has_stock_already": {"type": "boolean"},
            "about_sku_ids": {"type": "array", "items": _STR},
            "wants_to_end_call": {"type": "boolean"},
            "not_the_retailer": {"type": "boolean"},
            "interest": {
                "type": "string",
                "enum": ["INTERESTED", "NOT_INTERESTED", "UNCLEAR"],
            },
            "evidence": _STR,
        }),
        writes=False,
        requires_identity=False,
    ),
    ToolSpec(
        name="end_call",
        description=(
            "Close the call with a stated outcome. Use it once the conversation is "
            "finished, including when there is no order."
        ),
        parameters=_obj({
            "outcome": {
                "type": "string",
                "enum": [outcome.value for outcome in CallOutcome],
            },
            "summary": _STR,
        }, ["outcome"]),
        writes=True,
        requires_identity=False,
    ),
)

TOOLS_BY_NAME: dict[str, ToolSpec] = {spec.name: spec for spec in TOOL_SPECS}


@dataclass
class ToolContext:
    """Everything a handler needs about the call it is running inside.

    The retailer context and draft order are memoised for the duration of one turn.
    Several tools in a single turn commonly need the same retailer snapshot, and
    re-reading it would both cost queries and risk two tools in the same turn reasoning
    about different versions of the same facts.
    """

    services: Services
    session: ConversationSession
    iteration: int = 0
    # What the retailer actually said this turn. Tools need it to tell an amount the
    # retailer stated from one an agent inferred; empty when a tool is called outside
    # a turn, as the standalone MCP server does.
    utterance: str = ""

    _retailer_context: Any | None = field(default=None, repr=False)
    _draft_order: Any | None = field(default=None, repr=False)
    # What the agent declared about this turn: the products it raised, and what it
    # heard. The orchestrator reads these instead of parsing sentences.
    raised_skus: list[str] = field(default_factory=list)
    retailer_signal: dict[str, Any] | None = field(default=None)

    def note_raised(self, sku_ids: list[str]) -> None:
        for sku_id in sku_ids:
            if sku_id not in self.raised_skus:
                self.raised_skus.append(sku_id)

    def note_signal(self, signal: dict[str, Any]) -> None:
        """Merge, because a turn may report in more than one call. A flag once set
        true stays true: the agent does not un-hear something."""
        current = self.retailer_signal or {}
        for key, value in signal.items():
            if isinstance(value, bool):
                current[key] = bool(current.get(key)) or value
            elif key == "about_sku_ids":
                merged = list(current.get(key) or [])
                merged.extend(sku for sku in value if sku not in merged)
                current[key] = merged
            elif value not in (None, "", "UNCLEAR") or key not in current:
                current[key] = value
        self.retailer_signal = current

    @property
    def session_id(self) -> str:
        return self.session.session_id

    @property
    def retailer_id(self) -> str:
        return self.session.retailer_id

    @property
    def distributor_id(self) -> str:
        return self.session.distributor_id

    @property
    def may_disclose(self) -> bool:
        return self.session.may_disclose_account_data

    async def retailer_context(self) -> Any:
        if self._retailer_context is None:
            self._retailer_context = await self.services.retailer_context.get(
                self.retailer_id
            )
        return self._retailer_context

    async def draft_order(self) -> Any:
        """The call's working order, created on first use.

        A draft is created lazily rather than at call start so that a call which never
        reaches an order -- a refusal, a callback, a wrong number -- leaves no empty
        order rows behind.
        """
        if self._draft_order is None:
            self._draft_order = await self.services.orders.get_or_create_draft(
                session_id=self.session_id,
                retailer_id=self.retailer_id,
                distributor_id=self.distributor_id,
            )
            self.session.current_order_id = self._draft_order.order_id
        return self._draft_order

    def set_draft_order(self, order: Any) -> None:
        self._draft_order = order


Handler = Callable[[ToolContext, dict[str, Any]], Awaitable[dict[str, Any]]]


class ToolRegistry:
    """Validates and dispatches tool calls.

    Arguments arrive from a language model and are treated as untrusted: unknown names
    are rejected, unknown keys are dropped, and types are coerced or refused before any
    handler runs.
    """

    def __init__(self) -> None:
        self._handlers: dict[str, Handler] = {}

    def register(self, name: str) -> Callable[[Handler], Handler]:
        def decorator(handler: Handler) -> Handler:
            if name not in TOOLS_BY_NAME:
                raise KeyError(f"{name!r} is not a declared tool")
            self._handlers[name] = handler
            return handler

        return decorator

    def schemas(self, names: list[str] | None = None) -> list[JsonSchema]:
        chosen = names if names is not None else list(TOOLS_BY_NAME)
        return [TOOLS_BY_NAME[name].to_schema() for name in chosen if name in TOOLS_BY_NAME]

    def validate_arguments(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        spec = TOOLS_BY_NAME.get(name)
        if spec is None:
            raise MaricoError(f"unknown tool {name!r}")

        schema = spec.parameters
        properties: dict[str, Any] = schema.get("properties", {})
        cleaned: dict[str, Any] = {}

        for key, value in (arguments or {}).items():
            if key not in properties:
                continue   # drop unknown keys rather than passing them through
            expected = properties[key].get("type")
            if value is None:
                continue
            if expected == "integer":
                try:
                    coerced = int(value)
                except (TypeError, ValueError) as error:
                    from app.domain.exceptions import ToolArgumentInvalid

                    raise ToolArgumentInvalid(
                        f"{name}.{key} must be an integer, got {value!r}",
                        tool=name, argument=key,
                    ) from error
                cleaned[key] = coerced
            elif expected == "string":
                cleaned[key] = str(value).strip()
            elif expected == "boolean":
                cleaned[key] = bool(value) if not isinstance(value, str) else (
                    value.strip().lower() in {"true", "yes", "1"}
                )
            elif expected == "array":
                items = value if isinstance(value, (list, tuple)) else [value]
                cleaned[key] = [str(item).strip() for item in items if str(item).strip()]
            else:
                cleaned[key] = value

            enum = properties[key].get("enum")
            if enum and cleaned.get(key) not in enum:
                from app.domain.exceptions import ToolArgumentInvalid

                raise ToolArgumentInvalid(
                    f"{name}.{key} must be one of {enum}, got {cleaned.get(key)!r}",
                    tool=name, argument=key,
                )

        missing = [key for key in schema.get("required", []) if key not in cleaned]
        if missing:
            from app.domain.exceptions import ToolArgumentInvalid

            raise ToolArgumentInvalid(
                f"{name} is missing required argument(s): {', '.join(missing)}",
                tool=name, missing=missing,
            )
        return cleaned

    async def call(
        self, context: ToolContext, name: str, arguments: dict[str, Any], *, call_id: str
    ) -> ToolResult:
        handler = self._handlers.get(name)
        if handler is None:
            from app.domain.exceptions import ToolNotAllowed

            error = ToolNotAllowed(f"no handler registered for tool {name!r}", tool=name)
            return ToolResult(
                call_id=call_id, name=name, success=False, error_code=error.code,
                user_safe_message="I cannot do that.",
            )
        try:
            cleaned = self.validate_arguments(name, arguments)
            data = await handler(context, cleaned)
            return ToolResult(call_id=call_id, name=name, success=True, data=data)
        except MaricoError as error:
            # Domain errors are expected outcomes, not crashes: an out-of-stock SKU or
            # an ambiguous pack is information the agent needs, carried back with a
            # message it can safely say out loud.
            return ToolResult(
                call_id=call_id, name=name, success=False,
                data=dict(error.details), error_code=error.code,
                user_safe_message=error.user_safe_message,
            )
        except Exception as error:  # noqa: BLE001
            from app.domain.exceptions import ToolExecutionFailed

            # An unexpected exception is a bug, not a conversation outcome. The agent
            # gets a vague, safe message; the traceback goes to the log, because a
            # swallowed stack trace here would make a handler defect invisible.
            logger.exception("tool %s raised an unhandled exception", name)
            failure = ToolExecutionFailed(
                f"{name} failed: {error.__class__.__name__}", tool=name
            )
            return ToolResult(
                call_id=call_id, name=name, success=False, error_code=failure.code,
                user_safe_message=failure.user_safe_message,
            )


registry = ToolRegistry()
