"""A deterministic agent that needs no LLM.

It serves three purposes, and the third is the reason it is built to this standard
rather than as a stub:

1. **The test harness.** All nineteen Call_Scenarios run against it, so the business
   layer is verified without an API key, a network call or a cent of spend.
2. **The local-development default.** The whole application works before any key is
   configured.
3. **The live-demo fallback.** If the model API is unreachable during a demo, one
   environment variable switches to this and the system still takes orders. An agent
   whose correctness depends on a third party being up is not much of a prototype.

How it works: one turn is two passes. On the first it reads the retailer's intent and
asks for tools. The orchestrator runs them and calls back with typed results, and on
the second pass it turns those results into something to say. It therefore never states
a fact it did not get from a tool -- the same discipline the prompt asks of the language
model, here enforced by having nowhere else to get the fact from.

What it is not: a conversational model. It matches patterns, and fluent code-mixed
speech is exactly what the Gemini adapter is for.
"""

from __future__ import annotations

import uuid
from typing import Any

from app.application.ports.agent_port import (
    AgentContext,
    AgentTurnResult,
    ToolRequest,
    ToolResult,
)
from app.domain.enums import (
    ConversationStatus,
    EscalationReason,
    Language,
    OpportunityType,
    Speaker,
)
from app.domain.rules.consent_rules import ConsentKind
from app.domain.rules.intent_rules import (
    Intent,
    IntentReading,
    denies_being_the_retailer,
    detect_intents,
    extract_order_segments,
)
from app.domain.rules.quantity_parser import MEASUREMENT_UNITS, parse_quantity
from app.infrastructure.agents.phrasebook import anchor_phrase, refusal, say

_MAX_PITCH_ITEMS = 3

# Clauses of a conversion note that are not worth saying on a call.
#
# Two kinds. Some only restate what the retailer already said ("12 pieces stated
# directly"). Others are operator-facing prose -- which pack was preferred and why, and
# what the alternatives were -- which belongs in the trace, not in the middle of a Hindi
# sentence. What survives is the arithmetic: "10 litre -> 10 x 1 litre", which is the
# part the retailer has a right to hear because a rule was applied to their words.
_TRIVIAL_NOTE_MARKERS = (
    "stated directly",
    "selling unit",
    "matches the unit stated",
    "that pack is exactly",
    "alternative:",
)


def _worth_saying(note: str | None) -> str | None:
    """Keep the parts of a conversion note the retailer did not already say.

    A note can carry several clauses -- "same as the last order (31); 31 pieces
    (product's selling unit)". The first is a quantity the retailer never stated and
    therefore must hear; the second only restates their own words. Filtering clause by
    clause rather than all-or-nothing is the difference between "pichhli baar se
    double, 40 sachet likh liya" and a bare "40 sachet likh liya".
    """
    if not note:
        return None
    clauses: list[str] = []
    for part in note.split(";"):
        clauses.extend(part.split(". "))
    kept = [
        clause.strip(" .") for clause in clauses
        if clause.strip(" .")
        and not any(marker in clause.lower() for marker in _TRIVIAL_NOTE_MARKERS)
    ]
    return "; ".join(kept) or None


# Words that say a single count covers every product just named. Retailers use them
# constantly -- naming two products and then one number -- and the number lands at the
# end of the sentence, which is the half that survives a split on "aur".
_DISTRIBUTIVE_WORDS = frozenset({
    "dono", "donon", "dono's", "dono", "both", "each", "har", "harek", "per",
    "दोनों", "दोनो", "हर", "हरेक",
})


def _distributed_quantity(raw: str, segments: list[str]) -> int | None:
    """A count stated once for several products, or None.

    Returns it only when the sentence actually says the count is shared. Without that
    word, "Parachute 500 ml aur Saffola Gold 5 pack" means five of the Saffola alone,
    and spreading the five across both would invent an order the retailer never placed.
    """
    if len(segments) < 2:
        return None
    words = {token.strip(".,!?") for token in raw.lower().split()}
    if not (words & _DISTRIBUTIVE_WORDS):
        return None
    for segment in reversed(segments):
        parse = parse_quantity(segment)
        # A measurement is a pack size, not a count: "200 ml" each is not a quantity.
        if parse.count is not None and parse.unit_token not in MEASUREMENT_UNITS:
            return parse.count
    return None


def _option_list(candidates: Any) -> str:
    """The products a retailer is being asked to choose between, as a spoken list.

    Pack size first where the candidates differ only by pack, because "500 ml ya 1
    litre" is the question the retailer is actually being asked -- repeating the brand
    name three times is not.
    """
    if not candidates:
        return ""
    names: list[str] = []
    for candidate in candidates:
        if isinstance(candidate, dict):
            name = candidate.get("display_name") or candidate.get("sku_id") or ""
            if name:
                names.append(str(name))
    return ", ".join(names)


def _call_id() -> str:
    return f"mk_{uuid.uuid4().hex[:8]}"


class MockAgent:
    def __init__(self, note: str | None = None) -> None:
        self._note = note

    @property
    def provider_name(self) -> str:
        return "mock"

    @property
    def note(self) -> str | None:
        """Why the mock is in use, when it was chosen as a fallback rather than asked
        for. Surfaced in the health endpoint so a demo operator can see it."""
        return self._note

    async def process_turn(self, context: AgentContext) -> AgentTurnResult:
        utterance = self._latest_retailer_message(context)
        reading = detect_intents(utterance)

        if context.tool_results:
            return self._speak(context, reading)
        return self._act(context, reading)

    # --- pass one: choose tools -------------------------------------------
    def _act(self, context: AgentContext, reading: IntentReading) -> AgentTurnResult:
        language = context.active_language
        outlet = context.retailer_profile.get("outlet_name", "your shop")

        if "do_not_call" in context.turn_hints:
            # This call should not have been placed. Close it rather than selling.
            return self._tools([("end_call", {"outcome": "BLOCKED_DNC"})])

        if not context.identity_confirmed:
            return self._act_on_identity(context, reading, outlet=outlet)

        # Consent was read from the retailer's own words by the orchestrator. This is
        # the only route to submission, and the agent's part in it is to notice.
        if "consent_recorded" in context.turn_hints:
            return self._tools([("submit_confirmed_order", {})])

        # A qualified yes usually just needs acknowledging -- but when it carries an
        # actual edit ("nahi, 15 kar do") the edit is the point, so fall through to the
        # handlers that can make it.
        _EDITS = (Intent.ORDER_REQUEST, Intent.AMENDMENT, Intent.REMOVE_ITEM)
        if "consent_qualified" in context.turn_hints and not any(
            reading.has(intent) for intent in _EDITS
        ):
            return self._final(say(language, "consent_qualified"))

        if "consent_refused" in context.turn_hints:
            return self._final(say(language, "consent_refused"))

        handlers: list[tuple[Intent, Any]] = [
            (Intent.DNC_REQUEST, self._on_dnc),
            (Intent.HUMAN_REQUEST, self._on_human),
            (Intent.COMPLAINT, self._on_complaint),
            (Intent.DISCOUNT_REQUEST, self._on_discount),
            (Intent.CALLBACK_REQUEST, self._on_callback),
            (Intent.LANGUAGE_SWITCH, self._on_language_switch),
            (Intent.REMOVE_ITEM, self._on_remove),
            (Intent.ORDER_REQUEST, self._on_order),
            (Intent.AMENDMENT, self._on_amendment),
            (Intent.CONFIRM_ORDER, self._on_confirm),
            (Intent.STOCK_QUERY, self._on_stock_query),
            (Intent.PRICE_QUERY, self._on_price_query),
            (Intent.RECOMMENDATION_REQUEST, self._on_recommendation),
            (Intent.MARKET_INFO, self._on_market_info),
            (Intent.REFUSAL, self._on_refusal),
        ]
        for intent, handler in handlers:
            if reading.has(intent):
                result = handler(context, reading)
                if result is not None:
                    return result

        if (
            context.status is ConversationStatus.AWAITING_ORDER_CONFIRMATION
            and parse_quantity(reading.raw).count is not None
            and len((context.draft_order or {}).get("items", [])) == 1
        ):
            # "6 piece", said while the order is being read back. There is one line,
            # so there is one thing it can mean. Answering "I did not understand" to a
            # number the retailer just gave is the worst of both: it neither takes the
            # correction nor leaves the earlier quantity safely alone.
            return self._on_amendment(context, reading) or self._final(
                say(context.active_language, "unclear")
            )

        if reading.has(Intent.GREETING) and not context.draft_order:
            return self._open_with_pitch(context)

        if reading.consent is ConsentKind.AFFIRMED and (offered := self._offered(context)):
            # A yes to a question that offered a *product* is a yes to that product,
            # not to the order. Reading the order back here would quietly drop what
            # they just agreed to buy -- and the next yes would place an order that
            # never contained it.
            if len(offered) == 1:
                # They have not said how many, so that is the question.
                return self._clarification(say(language, "how_many", display=offered[0]))
            # A yes to a list of three is not a choice of one of them.
            return self._clarification(
                say(language, "which_one", options=", ".join(offered))
            )

        if reading.consent is ConsentKind.AFFIRMED and (
            context.draft_order or {}
        ).get("items"):
            # A yes, a cart, and nothing else to act on. They are agreeing to what is
            # in the order, so read it back. Reading back asks for confirmation and
            # places nothing, so this is safe to infer; placing the order would not be.
            # Unless the call still owes them a product they do not stock, in which
            # case that goes first and the read-back follows their answer.
            if calls := self._readback_calls(context):
                return self._tools(calls)

        return self._final(say(language, "unclear"))

    def _act_on_identity(
        self, context: AgentContext, reading: IntentReading, *, outlet: str
    ) -> AgentTurnResult:
        language = context.active_language

        if denies_being_the_retailer(reading.raw):
            return self._tools([
                ("confirm_retailer_identity", {"confirmed": False}),
                ("end_call", {"outcome": "WRONG_RETAILER"}),
            ])

        if reading.has(Intent.IDENTITY_DENY):
            # The rest of IDENTITY_DENY is "who is this?" -- not a wrong number, a
            # reasonable question from someone who has just picked up the phone.
            # Hanging up on them was the old behaviour and it was simply rude. Say
            # who is calling and ask again; nothing about the account is disclosed,
            # because identity is still unconfirmed.
            return self._clarification(say(language, "ask_identity", outlet=outlet))

        if reading.has(Intent.DNC_REQUEST):
            return self._tools([
                ("set_do_not_call", {"note": reading.raw}),
                ("end_call", {"outcome": "DNC_REQUESTED"}),
            ])

        if reading.has(Intent.HUMAN_REQUEST):
            return self._on_human(context, reading)

        affirmed = (
            reading.consent is ConsentKind.AFFIRMED
            or reading.has(Intent.IDENTITY_AFFIRM)
        )
        if affirmed:
            return self._tools([("confirm_retailer_identity", {"confirmed": True})])

        if not reading.raw:
            # Opening the call: nobody has said anything yet.
            return self._final(say(language, "ask_identity", outlet=outlet))

        # They said something, but not whether they are the right person. Asking again
        # is correct; guessing is not, because everything after this is a disclosure.
        return self._clarification(say(language, "ask_identity", outlet=outlet))

    # --- intent handlers --------------------------------------------------
    def _on_dnc(self, context: AgentContext, reading: IntentReading) -> AgentTurnResult:
        return self._tools([
            ("set_do_not_call", {"note": reading.raw}),
            ("end_call", {"outcome": "DNC_REQUESTED"}),
        ])

    def _on_human(self, context: AgentContext, reading: IntentReading) -> AgentTurnResult:
        return self._tools([
            ("create_escalation", {
                "reason": EscalationReason.HUMAN_REQUESTED.value,
                "summary": reading.raw or "retailer asked to speak to a person",
            }),
            ("end_call", {"outcome": "ESCALATED"}),
        ])

    def _on_complaint(
        self, context: AgentContext, reading: IntentReading
    ) -> AgentTurnResult:
        return self._tools([
            ("create_escalation", {
                "reason": EscalationReason.PREVIOUS_ORDER_COMPLAINT.value,
                "summary": reading.raw,
            }),
        ])

    def _on_discount(
        self, context: AgentContext, reading: IntentReading
    ) -> AgentTurnResult:
        return self._tools([
            ("create_escalation", {
                "reason": EscalationReason.DISCOUNT_REQUEST.value,
                "summary": reading.raw,
            }),
        ])

    def _on_callback(
        self, context: AgentContext, reading: IntentReading
    ) -> AgentTurnResult:
        return self._tools([
            ("schedule_callback", {
                "requested_time_text": reading.raw, "note": reading.raw,
            }),
            ("end_call", {"outcome": "CALLBACK_SCHEDULED"}),
        ])

    def _on_language_switch(
        self, context: AgentContext, reading: IntentReading
    ) -> AgentTurnResult:
        try:
            language = Language(reading.requested_language or "")
        except ValueError:
            language = Language.ENGLISH
        outlet = context.retailer_profile.get("outlet_name", "your shop")
        # The cart survives a language switch: it is state, not conversation.
        text = (
            say(language, "ask_identity", outlet=outlet)
            if not context.identity_confirmed
            else say(language, "identity_confirmed")
        )
        return AgentTurnResult(kind="final", text=text, language=language)

    def _on_remove(
        self, context: AgentContext, reading: IntentReading
    ) -> AgentTurnResult | None:
        sku_id = self._match_draft_sku(context, reading.raw)
        if sku_id is None:
            return None
        return self._tools([("remove_order_item", {"sku_id": sku_id})])

    def _on_order(
        self, context: AgentContext, reading: IntentReading
    ) -> AgentTurnResult | None:
        calls: list[tuple[str, dict[str, Any]]] = []
        amending = context.status is ConversationStatus.AWAITING_ORDER_CONFIRMATION

        segments = extract_order_segments(reading.raw)
        shared = _distributed_quantity(reading.raw, segments)

        for segment in segments:
            parse = parse_quantity(segment)
            count, unit = parse.count, parse.unit_token
            if shared is not None and (count is None or unit in MEASUREMENT_UNITS):
                # "X aur Y dono ki 5 qty": the count was said once, at the end, and it
                # covers both products. Splitting the sentence on "aur" leaves the
                # first half with no count at all -- and its only number is the pack
                # size in its own name, so reading that as the quantity silently
                # orders one 200 ml bottle when five were asked for.
                count, unit = shared, None
            arguments: dict[str, Any] = {"product_text": segment}
            if count is not None:
                arguments["quantity"] = count
                if unit:
                    arguments["unit"] = unit
            else:
                # Hand the raw words over so the service can refuse a vague quantity
                # with the right question rather than inventing a number.
                arguments["quantity_text"] = segment

            existing = self._match_draft_sku(context, segment)
            if amending and existing is not None and count is not None:
                # After a read-back, naming a product they already ordered is a
                # correction. Absolute, not additive: "15 kar do" means 15.
                calls.append(("update_order_item", {
                    "sku_id": existing, "quantity": count,
                    **({"unit": unit} if unit else {}),
                }))
            else:
                calls.append(("add_order_item", arguments))

        if not calls:
            return None
        if amending:
            # They changed something after the read-back, so the agreement they gave is
            # void: the snapshot hash has moved. Re-reading the *whole* order in the
            # same turn is the only honest next step -- otherwise the next "haan" is a
            # yes to a total they were never told.
            calls.extend(self._readback_calls(context))
        return self._tools(calls)

    def _on_amendment(
        self, context: AgentContext, reading: IntentReading
    ) -> AgentTurnResult | None:
        parse = parse_quantity(reading.raw)
        if parse.count is None:
            return None

        draft = context.draft_order or {}
        items = draft.get("items") or []
        sku_id = self._match_draft_sku(context, reading.raw)
        subject = context.turn_hints.get("question_was_about_sku")

        if sku_id is None and subject:
            # They are answering the question we asked, and that question was about a
            # specific product. The quantity belongs to that product -- including when
            # it is not in the cart, because a line refused for stock was never added
            # and "13 kar do" has to put it in rather than edit a different line.
            unit = {"unit": parse.unit_token} if parse.unit_token else {}
            tool = (
                "update_order_item"
                if any(item["sku_id"] == subject for item in items)
                else "add_order_item"
            )
            calls: list[tuple[str, dict[str, Any]]] = [
                (tool, {"sku_id": subject, "quantity": parse.count, **unit}),
            ]
            if context.status is ConversationStatus.AWAITING_ORDER_CONFIRMATION:
                calls.append(("request_order_confirmation", {}))
            return self._tools(calls)

        if sku_id is None:
            if len(items) != 1:
                # Several lines and no clue which one. Asking is the only honest move.
                return self._clarification(
                    say(
                        context.active_language,
                        "ask_question",
                        question=(
                            "Kis product ki quantity badalni hai?"
                            if context.active_language is Language.HINDI
                            else "Which product should I change?"
                        ),
                    )
                )
            sku_id = items[0]["sku_id"]

        arguments: dict[str, Any] = {"sku_id": sku_id, "quantity": parse.count}
        if parse.unit_token:
            arguments["unit"] = parse.unit_token
        calls: list[tuple[str, dict[str, Any]]] = [("update_order_item", arguments)]
        if context.status is ConversationStatus.AWAITING_ORDER_CONFIRMATION:
            # Same reason as in _on_order: an amendment mid-confirmation voids the
            # agreement, and the revised order has to be read back in full.
            calls.extend(self._readback_calls(context))
        return self._tools(calls)

    def _on_confirm(
        self, context: AgentContext, reading: IntentReading
    ) -> AgentTurnResult | None:
        if not (context.draft_order or {}).get("items"):
            return None
        calls = self._readback_calls(context)
        return self._tools(calls) if calls else None

    def _on_stock_query(
        self, context: AgentContext, reading: IntentReading
    ) -> AgentTurnResult:
        return self._tools([("search_products", {"query": reading.raw, "limit": 5})])

    def _on_price_query(
        self, context: AgentContext, reading: IntentReading
    ) -> AgentTurnResult:
        return self._tools([("search_products", {"query": reading.raw, "limit": 5})])

    def _on_recommendation(
        self, context: AgentContext, reading: IntentReading
    ) -> AgentTurnResult:
        return self._tools([("get_recommendations", {})])

    def _on_market_info(
        self, context: AgentContext, reading: IntentReading
    ) -> AgentTurnResult:
        return self._tools([
            ("record_market_insight", {
                "category": "RETAILER_REPORTED", "note": reading.raw,
            }),
        ])

    def _on_refusal(
        self, context: AgentContext, reading: IntentReading
    ) -> AgentTurnResult:
        hints = context.turn_hints
        if "refusal_before_any_offer" in hints or "one_new_thing_to_try" in hints:
            # Either nothing has been put to them yet, or they have turned down the
            # usual order and have not yet heard about anything outside it. One named
            # product with its reason, then their answer decides. When the orchestrator
            # has named which product, that is the one -- it picked the thing they do
            # not already buy, which is the whole point of the extra attempt.
            suggestion = (
                hints.get("one_new_thing_display") or self._next_suggestion(context)
            )
            if suggestion is not None:
                # A product they have never bought cannot be "due" -- "you have not
                # ordered this in a while" is false about something they have never
                # ordered, and a retailer notices.
                template = (
                    "new_product" if hints.get("one_new_thing_display") else
                    "last_suggestion"
                )
                return self._clarification(
                    say(context.active_language, template, display=suggestion)
                )

        if (context.draft_order or {}).get("items"):
            # A "no" with a basket already in hand is a no to the *suggestion*, not to
            # the order. Ending the call here would throw away lines the retailer asked
            # for and record the whole thing as a refusal. Read back what they did ask
            # for instead; a genuine "cancel everything" arrives as a removal, not as a
            # declined cross-sell.
            if calls := self._readback_calls(context):
                return self._tools(calls)

        return self._tools([("end_call", {"outcome": "NO_ORDER_REFUSED"})])

    # --- pass two: say what the tools found -------------------------------
    def _speak(self, context: AgentContext, reading: IntentReading) -> AgentTurnResult:
        language = context.active_language
        results = context.tool_results
        by_name = {result.name: result for result in results}

        if "submit_confirmed_order" in by_name:
            result = by_name["submit_confirmed_order"]
            if result.success:
                return self._final(say(
                    language, "order_placed",
                    order_id=result.data.get("order_id"),
                    total=result.data.get("subtotal_inr"),
                ))
            # Never report success the backend did not give.
            return self._final(say(
                language, "order_not_placed",
                reason=result.user_safe_message or "stock changed",
            ))

        if "request_order_confirmation" in by_name:
            result = by_name["request_order_confirmation"]
            if result.success:
                return self._final(say(
                    language, "readback",
                    lines="; ".join(result.data.get("readback_lines") or []),
                    total=result.data.get("subtotal_inr"),
                ))
            return self._final(say(
                language, "readback_blocked",
                problem=result.user_safe_message or "a line cannot be fulfilled",
            ))

        if "create_escalation" in by_name and by_name["create_escalation"].success:
            escalation = by_name["create_escalation"].data
            reason = escalation.get("reason")
            if reason == EscalationReason.DISCOUNT_REQUEST.value:
                return self._final(say(language, "discount"))
            if reason == EscalationReason.HUMAN_REQUESTED.value:
                return self._final(say(language, "human"))
            return self._final(say(
                language, "complaint",
                escalation_id=escalation.get("escalation_id"),
            ))

        if "set_do_not_call" in by_name:
            return self._final(say(language, "dnc"))

        if "schedule_callback" in by_name:
            result = by_name["schedule_callback"]
            when = (result.data or {}).get("requested_window_raw")
            if result.success and when:
                return self._final(say(language, "callback", when=when))
            return self._final(say(language, "callback_unclear"))

        if "record_market_insight" in by_name:
            return self._final(say(language, "insight"))

        if "confirm_retailer_identity" in by_name:
            result = by_name["confirm_retailer_identity"]
            if not (result.data or {}).get("identity_confirmed"):
                return self._final(say(language, "identity_wrong"))
            return self._open_with_pitch(context, prefix=say(language, "identity_confirmed"))

        if "offer_product" in by_name and by_name["offer_product"].success:
            # Working down the ranked list. Which sentence depends on where the product
            # came from: "you have not ordered this in a while" is false about something
            # they have never ordered, and a retailer notices.
            data = by_name["offer_product"].data or {}
            if data.get("recorded") and data.get("display_name"):
                ranked = next(
                    (
                        item for item in context.recommendations
                        if item.get("sku_id") == data.get("sku_id")
                    ),
                    None,
                )
                is_refill = (
                    ranked is not None
                    and ranked.get("type") == OpportunityType.REPLENISHMENT.value
                )
                template = "last_suggestion" if is_refill else "new_product"
                return self._clarification(
                    say(language, template, display=data["display_name"])
                )

        if "get_recommendations" in by_name:
            return self._final(self._pitch_text(context, by_name["get_recommendations"]))

        if "search_products" in by_name:
            return self._final(self._product_answer(context, by_name["search_products"]))

        line_results = [
            result for result in results
            if result.name in {"add_order_item", "update_order_item", "remove_order_item"}
        ]
        if line_results:
            return self._final(self._line_text(context, line_results))

        # Checked last, not first. end_call usually travels with the tool that recorded
        # the outcome, and that tool's line is the one the retailer needs -- the
        # callback time, the escalation reference. A bare "have a good day" in its
        # place would drop the only useful thing in the turn.
        if "end_call" in by_name:
            outcome = (by_name["end_call"].data or {}).get("outcome")
            return self._final(self._closing_line(context, outcome))

        return self._final(say(language, "unclear"))

    # --- text builders ----------------------------------------------------
    def _closing_line(self, context: AgentContext, outcome: str | None) -> str:
        language = context.active_language
        mapping = {
            "WRONG_RETAILER": "identity_wrong",
            "DNC_REQUESTED": "dnc",
            "NO_ORDER_REFUSED": "refusal",
            "BLOCKED_DNC": "dnc",
            "ESCALATED": "human",
            "CALLBACK_SCHEDULED": "closing",
        }
        return say(language, mapping.get(outcome or "", "closing"))

    def _open_with_pitch(
        self, context: AgentContext, *, prefix: str = ""
    ) -> AgentTurnResult:
        if not context.recommendations:
            return self._tools([("get_recommendations", {})])
        text = self._pitch_from(context, context.recommendations)
        return self._final(" ".join(part for part in (prefix, text) if part))

    def _pitch_text(self, context: AgentContext, result: ToolResult) -> str:
        if not result.success:
            return say(context.active_language, "nothing_to_pitch")
        return self._pitch_from(
            context, result.data.get("recommendations") or []
        )

    def _pitch_from(
        self, context: AgentContext, recommendations: list[dict[str, Any]]
    ) -> str:
        language = context.active_language
        if not recommendations:
            return say(language, "nothing_to_pitch")
        items = "; ".join(
            self._pitch_item(language, item)
            for item in recommendations[:_MAX_PITCH_ITEMS]
        )
        return say(
            language, "opening_pitch",
            outlet=context.retailer_profile.get("outlet_name", "your shop"),
            items=items,
        )

    def _pitch_item(self, language: Language, item: dict[str, Any]) -> str:
        """One recommendation, in the language of the call.

        The service's ``explanation`` is English prose. Dropping it into a Hindi
        sentence reads badly, so in Hindi the reason is rebuilt from the numeric facts
        -- which need no translation -- rather than translated on the fly. Fluent
        phrasing in all ten languages is the language model's job, not this one's.
        """
        if language is not Language.HINDI:
            return f"{item['display_name']} ({item['explanation']})"

        facts = item.get("facts") or {}
        days = facts.get("days_since_last_order")
        quantity = facts.get("last_order_quantity_units")
        if days is not None and quantity is not None:
            reason = f"{days} din pehle {quantity} liye the"
        elif item["type"] == "TRADE_UP":
            reason = "bada pack behtar margin deta hai"
        elif item["type"] == "CROSS_SELL":
            reason = "aapke baaki saman ke saath chalta hai"
        else:
            reason = "aapke liye theek rahega"
        return f"{item['display_name']} ({reason})"

    def _product_answer(self, context: AgentContext, result: ToolResult) -> str:
        """Answer a stock or price question from the tool result only.

        If the catalogue did not resolve the retailer's words, the honest answer is a
        question back, not a plausible-sounding product.
        """
        language = context.active_language
        if not result.success:
            return say(language, "unclear")

        data = result.data or {}
        if data.get("unknown_product"):
            return say(language, "unclear")
        if data.get("ambiguous"):
            return say(
                language, "ask_question",
                question=data.get("ambiguity_question") or "Which pack size?",
            )

        products = data.get("products") or []
        if not products:
            return say(language, "unclear")

        product = products[0]
        # One more tool call is needed for stock: price is in the catalogue, stock is
        # not, and guessing it is the one thing never to do.
        return say(
            language, "price_answer",
            answer=(
                f"{product['display_name']} ka distributor rate "
                f"{product['billing_price_inr']} rupees hai."
                if language is Language.HINDI
                else f"{product['display_name']} is "
                     f"{product['billing_price_inr']} rupees at distributor price."
            ),
        )

    def _line_text(self, context: AgentContext, results: list[ToolResult]) -> str:
        """What to say after editing the order.

        It always ends with something for the retailer to answer. An acknowledgement on
        its own -- "noted, and noted" -- hands the call back to a shopkeeper who has no
        idea whether the agent is waiting for them or has simply stopped, and on a real
        phone line that silence ends the call. A refusal already carries its own
        question, so the closing prompt is only added when nothing else asked one.
        """
        language = context.active_language
        parts: list[str] = []
        asked = False

        for result in results:
            data = result.data or {}
            if not result.success:
                parts.append(result.user_safe_message or say(language, "unclear"))
                asked = True
                continue

            if result.name == "remove_order_item":
                parts.append(
                    "Hata diya." if language is Language.HINDI else "I have removed it."
                )
                continue

            if data.get("added"):
                line = data["line"]
                description = (
                    f"{line['display_name']} x {line['quantity_units']} "
                    f"{line['selling_unit']}"
                )
                # The conversion note is only worth saying when a conversion actually
                # happened. "12 pieces stated directly" tells the retailer nothing they
                # did not just say, and in Hindi it is an English clause for no gain.
                note = anchor_phrase(
                    language,
                    data.get("quantity_anchor"),
                    base=data.get("anchor_base_units"),
                ) or _worth_saying(data.get("conversion_note"))
                key = "conversion_applied" if note else "line_added"
                parts.append(say(language, key, line=description, note=note))
                continue

            # Refused: the specifics are the valuable part of the result.
            question = data.get("ask_retailer")
            asked = True
            parts.append(refusal(
                language,
                data.get("reason_code"),
                fallback=question or say(language, "unclear"),
                display=self._refused_display(data),
                available=data.get("available_units"),
                options=_option_list(data.get("candidates")),
            ))

        if parts and not asked:
            # The moment to sell something else is while the order is still open --
            # once it is submitted the call is over and nothing can be added to it.
            # One named product, not a list: a list is a catalogue, and a retailer
            # answers a catalogue with "nahi".
            suggestion = self._next_suggestion(context)
            parts.append(
                say(language, "cross_sell", display=suggestion) if suggestion
                else say(language, "anything_else")
            )
        return " ".join(parts)

    # --- helpers ----------------------------------------------------------
    def _refused_display(self, data: dict[str, Any]) -> str:
        """A name for the product that was refused, for the refusal line.

        Taken from the candidate the service identified. When it could not identify
        one, the refusal templates that need a name are not the ones that fire.
        """
        if data.get("display_name"):
            return str(data["display_name"])
        candidates = data.get("candidates") or []
        if candidates:
            return str(candidates[0].get("display_name") or "Ye product")
        return "Ye product"

    def _latest_retailer_message(self, context: AgentContext) -> str:
        for message in reversed(context.messages):
            if message.speaker is Speaker.RETAILER:
                return message.content
        return ""

    def _match_draft_sku(self, context: AgentContext, text: str) -> str | None:
        """Find which draft line the retailer is talking about.

        Matched on the words actually in the line's own name, so "oats hata do" finds
        the oats line without the agent having to resolve the catalogue again.
        """
        draft = context.draft_order or {}
        lowered = (text or "").lower()
        best: tuple[int, str] | None = None

        for item in draft.get("items") or []:
            name = f"{item.get('product_name', '')} {item.get('pack_size', '')}".lower()
            tokens = [token for token in name.replace("-", " ").split() if len(token) > 2]
            hits = sum(1 for token in tokens if token in lowered)
            if hits and (best is None or hits > best[0]):
                best = (hits, item["sku_id"])
        return best[1] if best else None

    # --- result constructors ----------------------------------------------
    def _tools(self, calls: list[tuple[str, dict[str, Any]]]) -> AgentTurnResult:
        return AgentTurnResult(
            kind="tool_calls",
            tool_calls=[
                ToolRequest(call_id=_call_id(), name=name, arguments=arguments)
                for name, arguments in calls
            ],
            metadata={"provider": self.provider_name},
        )

    def _final(self, text: str) -> AgentTurnResult:
        return AgentTurnResult(
            kind="final", text=text, metadata={"provider": self.provider_name}
        )

    @staticmethod
    def _tool_names(context: AgentContext) -> set[str]:
        return {tool["name"] for tool in context.allowed_tools}

    def _readback_calls(self, context: AgentContext) -> list[tuple[str, dict[str, Any]]]:
        """Read the order back, or make the one offer the policy is waiting for.

        ``ToolPolicy`` withholds the read-back while a ranked product the retailer does
        not stock has never been put to them. Rather than re-deriving that rule here,
        this reads the decision: if the tool is on the turn's list, use it; if it is
        not, make the attempt that puts it back on the list. Two copies of one rule
        drift apart, and the policy is the copy that counts.
        """
        if "request_order_confirmation" in self._tool_names(context):
            return [("request_order_confirmation", {})]
        owed = self._new_product_owed(context)
        if owed is None:
            return []
        return [("offer_product", {"sku_id": owed["sku_id"], "asked_for_the_order": True})]

    @staticmethod
    def _new_product_owed(context: AgentContext) -> dict[str, Any] | None:
        """The product the server says this call still owes the retailer.

        Read from the hints rather than picked again out of ``recommendations``. Only
        the server knows what has been offered and refused on this call -- the agent
        sees a ranked list and a short message window -- and an agent that chose for
        itself re-offered the product it had just been told no about.
        """
        hint = str(context.turn_hints.get("ask_about_next") or "")
        if not hint:
            return None
        # The hint names the product, without a SKU code -- a code in that position was
        # once copied into an order line for a different product. The ranked list this
        # turn already holds the code, so the name is matched back against it.
        name = hint.split(" -- ")[0].strip()
        ranked = next(
            (
                item for item in context.recommendations
                if str(item.get("display_name") or "") == name
            ),
            None,
        )
        if ranked is None or not ranked.get("sku_id"):
            return None
        if ranked.get("stock_status") == "Out of stock":
            return None        # never offer what the distributor cannot send
        return {"sku_id": ranked["sku_id"], "display_name": name, "ranked": ranked}

    @staticmethod
    def _next_suggestion(context: AgentContext) -> str | None:
        """The best-ranked product that is not in the order and has not been raised.

        Ranked by the recommendation rules, so this is the same ordering the console
        shows and the same reasons back it. Offered once: a product the retailer has
        already heard about and not taken is a product they have declined, and asking
        again is how a useful suggestion becomes a nuisance.
        """
        in_cart = {
            item.get("sku_id") for item in (context.draft_order or {}).get("items", [])
        }
        # Only this turn's own words are scanned, to avoid suggesting twice in one
        # breath. Whether a product was raised *earlier in the call* is not read out
        # of the transcript at all: the orchestrator records it against the session
        # and a declined product never reaches this list. The transcript here is a
        # window of the last few messages, so on a long call it is the wrong place to
        # look for a decision taken twenty turns ago.
        said = " ".join(
            message.content.lower()
            for message in context.messages[-2:]
            if message.speaker is Speaker.AGENT and message.content
        )
        for recommendation in context.recommendations:
            name = str(recommendation.get("display_name") or "")
            if not name or recommendation.get("sku_id") in in_cart:
                continue
            if recommendation.get("stock_status") == "Out of stock":
                continue        # never offer what the distributor cannot send
            # Declined means they turned down *this* offer, not that the product was
            # among the three in the opening pitch. The marker is taken from the
            # phrase itself so it cannot drift from what was actually said.
            already = say(
                context.active_language, "cross_sell", display=name
            ).split("--")[0].strip().lower()
            if already and already in said:
                continue
            return name
        return None

    @staticmethod
    def _offered(context: AgentContext) -> list[str]:
        """The products the agent's last question put on the table.

        Only products the system itself proposed are considered, and only while they
        are not already in the order: this reads what the agent offered, never what the
        retailer might have meant.
        """
        asked = context.turn_hints.get("answering_your_question")
        if not isinstance(asked, str) or "?" not in asked:
            return []
        in_cart = {
            item.get("sku_id") for item in (context.draft_order or {}).get("items", [])
        }
        lowered = asked.lower()
        return [
            name
            for recommendation in context.recommendations
            if (name := str(recommendation.get("display_name") or ""))
            and name.lower() in lowered
            and recommendation.get("sku_id") not in in_cart
        ]

    def _clarification(self, text: str) -> AgentTurnResult:
        return AgentTurnResult(
            kind="clarification", text=text, metadata={"provider": self.provider_name}
        )
