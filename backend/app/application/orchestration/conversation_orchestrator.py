"""The reasoning loop, and every gate around it.

One turn, in order:

1. Persist what the retailer said. It is evidence, so it is recorded before anything
   acts on it.
2. Read consent from those words deterministically. The model is not consulted. If the
   retailer agreed to a read-back, consent is recorded against that exact snapshot
   here, which is the only way ``submit_confirmed_order`` ever becomes available.
3. Build a bounded, disclosure-filtered context and the policy-derived tool list.
4. Loop: ask the agent, validate and dispatch any tool calls, feed typed results back.
   At most ``MAX_TOOL_ITERATIONS`` passes.
5. Resolve the status through the state machine, persist the reply, return the turn.

The loop is bounded because an unbounded one is a cost incident and, worse, a retailer
left listening to silence. When it exhausts, the agent says something true about not
having got there rather than inventing a conclusion.

What the model cannot do, by construction rather than by instruction: give consent,
set a price, reach a tool the policy withheld, or move the session into a state that
asserts something it did not do.
"""

from __future__ import annotations

import dataclasses
import uuid
from dataclasses import dataclass, field
from collections.abc import Sequence
from typing import Any

from app.application.orchestration.context_builder import ContextBuilder, TurnContext
from app.application.orchestration import state_machine
from app.application.orchestration.tool_policy import ToolPolicy, consent_is_live
from app.application.ports.agent_port import (
    AgentPort,
    AgentTurnResult,
    ToolRequest,
    ToolResult,
)
from app.container import Services
from app.domain.entities import ConversationMessage, ConversationSession
from app.domain.enums import (
    CallOutcome,
    OpportunityType,
    ConversationStatus,
    Language,
    Speaker,
)
from app.domain.exceptions import AgentUnavailable, MaricoError, SessionNotActive
from app.domain.rules.consent_rules import ConsentKind, detect_consent
from app.domain.rules.intent_rules import (
    Intent,
    asks_to_end_call,
    detect_intents,
    denies_being_the_retailer,
    means_all_of_them,
    proposes_a_product,
    states_sufficient_stock,
)

from app.domain.rules.dnc_rules import mentions_dnc_request
from app.infrastructure.mcp.client import InProcessToolAdapter
from app.infrastructure.mcp.tool_registry import ToolContext


@dataclass(slots=True)
class TurnOutcome:
    """Everything that happened in one turn, for the API and the console trace."""

    session: ConversationSession
    reply: ConversationMessage | None
    tool_results: list[ToolResult] = field(default_factory=list)
    iterations: int = 0
    consent_kind: ConsentKind = ConsentKind.NONE
    status_refusal: str | None = None
    hit_iteration_limit: bool = False
    language_switched: bool = False
    order: Any | None = None

    @property
    def reply_text(self) -> str:
        """What the agent said, as text. Empty when it said nothing."""
        return self.reply.content if self.reply else ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session.session_id,
            "status": self.session.status.value,
            "active_language": self.session.active_language.value,
            "identity_confirmed": self.session.identity_confirmed,
            "reply": self.reply.content if self.reply else None,
            "reply_message_id": self.reply.message_id if self.reply else None,
            "iterations": self.iterations,
            "consent": self.consent_kind.value,
            "language_switched": self.language_switched,
            "hit_iteration_limit": self.hit_iteration_limit,
            "status_refusal": self.status_refusal,
            "tool_calls": [
                {
                    "call_id": result.call_id,
                    "name": result.name,
                    "success": result.success,
                    "error_code": result.error_code,
                    "message": result.user_safe_message,
                }
                for result in self.tool_results
            ],
        }


class ConversationOrchestrator:
    def __init__(
        self,
        services: Services,
        agent: AgentPort,
        *,
        policy: ToolPolicy | None = None,
    ) -> None:
        self._services = services
        self._agent = agent
        self._policy = policy or ToolPolicy()
        self._builder = ContextBuilder(services, self._policy)

    @property
    def max_iterations(self) -> int:
        return self._services.settings.max_tool_iterations

    async def handle_turn(
        self,
        session: ConversationSession,
        utterance: str,
        *,
        language: Language | None = None,
    ) -> TurnOutcome:
        if not session.is_active:
            raise SessionNotActive(
                f"session {session.session_id} is {session.status.value}",
                session_id=session.session_id,
            )

        services = self._services
        now = services.clock.now()

        # Snapshotted before anything runs, so what gets written to the retailer's
        # cross-call memory at the end of the turn is this turn's delta and not the
        # whole call's -- a product offered on turn two is not re-recorded on turn six.
        offers_before = set(session.offered_skus)
        declines_before = set(session.declined_skus)

        language_switched = False
        if language is not None:
            language_switched = session.switch_language(language, now=now)

        open_order = await services.order_repository.active_draft_for_session(
            session.session_id
        )
        order_has_lines = bool(open_order and open_order.lines)

        await services.conversations.append_message(ConversationMessage(
            message_id=f"msg_{uuid.uuid4().hex[:12]}",
            session_id=session.session_id,
            speaker=Speaker.RETAILER,
            content=utterance,
            created_at=now,
            language=session.active_language,
        ))

        # A suggestion made last turn is answered this turn, however it is answered.
        # Held from here so it can be closed at the end, once it is known whether the
        # product ended up in the order. Classifying the words instead does not work:
        # an ordinary "Parachute 500 ml ka 12 piece bhej do" reads as qualified
        # consent, and reading that as a refusal retires the whole ranked list on the
        # retailer's first order.
        answered_offers = session.open_offers

        consent = detect_consent(utterance)

        if answered_offers and consent.kind is ConsentKind.REFUSED and order_has_lines:
            # "Nahi" to "shall I add the oats?" refuses the oats. The retailer is
            # finishing an order they have already built, not cancelling it, and
            # reading one word as the latter would throw the basket away.
            consent = dataclasses.replace(consent, kind=ConsentKind.NONE)

        consent_hints = await self._apply_consent(session, consent, utterance)

        hanging_up = asks_to_end_call(utterance)
        if hanging_up:
            consent_hints["retailer_is_hanging_up"] = (
                "The retailer has asked to end the call. Say a short goodbye and "
                "call end_call. Do not pitch, do not ask another question."
            )

        wrong_number = (
            not session.identity_confirmed and denies_being_the_retailer(utterance)
        )
        if wrong_number:
            consent_hints["not_the_retailer"] = (
                "This is not the retailer -- wrong number, or they are not there. "
                "Apologise briefly and call end_call with WRONG_RETAILER. Say nothing "
                "about the account: no products, no past orders, no outlet details."
            )

        if session.status is ConversationStatus.CREATED:
            session.status = ConversationStatus.IDENTIFYING if not session.identity_confirmed \
                else ConversationStatus.ACTIVE
        if session.pending_clarification or session.pending_subject_sku:
            # The question has now been answered, well or badly. Either way it is no
            # longer outstanding, and leaving it set would have the agent re-ask it --
            # so it is cleared here and handed to this turn as a hint instead. The
            # hint is what makes a bare "13 kar do" resolvable: it says which product
            # the retailer is answering about, so the quantity cannot land on the
            # wrong line.
            consent_hints["answering_your_question"] = (
                session.pending_clarification
                or "the question you asked about this product"
            )
            if session.pending_subject_sku:
                consent_hints["question_was_about_sku"] = session.pending_subject_sku
            session.set_pending_clarification(None, now=now)
            session.set_pending_subject(None, now=now)
        await services.conversations.save_session(session)

        # Held, not discarded: the agent declares through it what it raised and what
        # it heard, and the orchestrator reads those back after the turn instead of
        # matching patterns against sentences.
        tool_context = ToolContext(
            services=services, session=session, utterance=utterance
        )
        adapter = InProcessToolAdapter(tool_context)

        turn = await self._builder.build(session, extra_hints=consent_hints)

        if states_sufficient_stock(utterance):
            # "Sab already stock hai" is an answer, not a question. Whatever the last
            # line put on the table is refused by it -- all of it, not just the one
            # product that happened to be awaiting a yes. Recorded before the agent
            # sees the turn, and the context rebuilt, so the products are gone from
            # the ranked list rather than present with a note asking for restraint.
            # Which products they meant. An open offer is the thing awaiting an
            # answer, so it is the thing being answered. Only when they say "sab" is
            # the whole of the previous line retired -- "wo already stock hai" means
            # *that* one, and reading it as all three empties the ranked list and
            # leaves the call with nothing to sell. Precision here belongs to the
            # model's reported signal; this is the fallback, so it errs small.
            stocked = list(answered_offers)
            if not stocked and means_all_of_them(utterance):
                stocked = _products_named_in(
                    _last_agent_line(turn.agent_context.messages),
                    turn.agent_context.recommendations,
                )
            answered_offers = []
            consent_hints["retailer_says_they_are_stocked"] = (
                "The retailer just said they already have stock. They can see their "
                "shelf and the system cannot: accept it, do not argue the point or "
                "repeat a reorder-due figure at them."
            )
            if stocked:
                session.record_decline(stocked, now=services.clock.now())
                await services.conversations.save_session(session)
            turn = await self._builder.build(session, extra_hints=consent_hints)

        forced_pitch = False
        if consent.kind is ConsentKind.REFUSED and not _anything_pitched_yet(
            session, turn
        ):
            # A no, but to nothing in particular. "Kuch mangwane ki zaroorat nahi hai"
            # in answer to "how is your stock" is a brush-off of a general question,
            # not a decision about a product -- because no product has been put to
            # them yet. Accepting it closes the call before the call has happened.
            # One named suggestion with a reason earns a real answer; after that, a
            # no is a no and is taken as one.
            consent_hints.pop("refusal_detected", None)
            forced_pitch = True
            consent_hints["refusal_before_any_offer"] = (
                "They have said no, but nothing specific has been offered yet, so "
                "this is a no to a general question rather than to a product. Before "
                "accepting it, name exactly ONE product from the ranked list with the "
                "reason it is there -- how long since they last took it. One product, "
                "one sentence, no catalogue. If they turn that down too, accept it "
                "and close, or ask for a better time."
            )
            turn = await self._builder.build(session, extra_hints=consent_hints)

        elif consent.kind is ConsentKind.REFUSED and (
            newcomer := _untried_new_product(session, turn)
        ):
            # They have turned down their usual order. That is a decision about the
            # things they already stock, and it is not the same as "nothing today" --
            # a telecaller who stops here can only ever re-sell the existing basket.
            # One product they do *not* buy, with the market evidence behind it, then
            # their answer stands. Offering it records it, so this fires once.
            forced_pitch = True
            consent_hints["one_new_thing_sku"] = newcomer["sku_id"]
            consent_hints["one_new_thing_display"] = newcomer["display_name"]
            consent_hints["one_new_thing_to_try"] = (
                f"They have declined what they usually order. Before accepting that, "
                f"offer {newcomer['display_name']} ({newcomer['sku_id']}) -- they do "
                f"not stock it, and {newcomer['explanation']} Say that plainly, in one "
                f"sentence, and ask once. If they say no, accept it and close well."
            )
            turn = await self._builder.build(session, extra_hints=consent_hints)

        collected: list[ToolResult] = []
        iterations = 0
        hit_limit = False
        result: AgentTurnResult | None = None

        while iterations < self.max_iterations:
            iterations += 1
            try:
                result = await self._agent.process_turn(turn.agent_context)
            except MaricoError:
                raise
            except Exception as error:  # noqa: BLE001
                raise AgentUnavailable(
                    f"{self._agent.provider_name} failed: {error.__class__.__name__}"
                ) from error

            if result.kind != "tool_calls" or not result.tool_calls:
                break

            round_results = await self._dispatch(
                result.tool_calls, turn, adapter, iteration=iterations
            )
            collected.extend(round_results)

            # Rebuild rather than patch: a tool may have confirmed identity, changed
            # the order or ended the call, and each of those changes what the agent is
            # allowed to do next. Carrying a stale tool list forward is how an agent
            # ends up calling something it is no longer permitted to.
            turn = await self._builder.build(
                session, tool_results=collected, extra_hints=consent_hints
            )

            if session.status.is_terminal:
                # The call is over -- a tool recorded the outcome. Go round once more
                # with no tools at all, so the agent's only possible contribution is
                # the closing line the retailer still needs to hear.
                turn = TurnContext(
                    agent_context=turn.agent_context.with_tools([]),
                    decision=turn.decision,
                    order=turn.order,
                    retailer_context=turn.retailer_context,
                )
                result = await self._agent.process_turn(turn.agent_context)
                break
        else:
            hit_limit = True

        reply_text = self._reply_text(result, hit_limit=hit_limit)
        status_refusal = None

        if result is not None and result.language is not None:
            language_switched = (
                session.switch_language(result.language, now=services.clock.now())
                or language_switched
            )

        if result is not None and result.proposed_status is not None:
            resolved, status_refusal = state_machine.resolve(
                session.status, result.proposed_status, source="agent"
            )
            session.status = resolved

        if result is not None and result.kind == "clarification" and reply_text:
            session.set_pending_clarification(reply_text, now=services.clock.now())
            if session.status is ConversationStatus.ACTIVE:
                session.status = ConversationStatus.AWAITING_CLARIFICATION
        elif reply_text.rstrip().endswith(("?", "?")):
            # Any question the agent asks is remembered, not only the ones a tool
            # forced. The retailer's "haan" next turn is an answer to *this*, and
            # without it a yes to "shall I add the oats?" was read as a yes to the
            # order. The status is deliberately left alone: an ordinary question in
            # the flow of a call is not the call waiting on a clarification.
            session.set_pending_clarification(reply_text, now=services.clock.now())

        # Close what was asked, then note what was newly asked. A suggestion the
        # retailer did not take is not offered again: they have heard it once, and a
        # second airing is how a useful suggestion becomes nagging.
        if answered_offers:
            in_order = {line.sku_id for line in (turn.order.lines if turn.order else [])}
            session.record_decline(
                [sku for sku in answered_offers if sku not in in_order],
                now=services.clock.now(),
            )

        named = _products_named_in(reply_text, turn.agent_context.recommendations)
        if tool_context.raised_skus:
            # The agent said what it was putting to them, so nothing here needs to be
            # inferred from the sentence it wrote. offer_product has already recorded
            # the ones it actually asked for the order on.
            pass
        elif len(named) == 1 and proposes_a_product(reply_text):
            # Exactly one, and actually offered. Both halves matter. A reply naming
            # several is the opening pitch reading out the ranked list, and a retailer
            # who picks one of three has not refused the other two -- and a reply that
            # merely *mentions* one ("Parachute ka stock kaisa chal raha hai?") has
            # put nothing on the table for them to answer. Recording that as an offer
            # is what made a later "I don't want" read as a decision about Parachute
            # and close a call in which nothing had been offered at all.
            session.record_offer(named, now=services.clock.now())
        elif forced_pitch:
            # This turn existed to make one concrete offer, so something must be
            # recorded whatever came back -- otherwise the same refusal keeps being
            # treated as the first one and the agent pitches again on every no. One
            # extra attempt, then their answer stands.
            session.record_offer(
                named or [
                    sku for item in turn.agent_context.recommendations[:1]
                    if (sku := str(item.get("sku_id") or ""))
                ],
                now=services.clock.now(),
            )

        reply = None
        if reply_text:
            reply = await services.conversations.append_message(ConversationMessage(
                message_id=f"msg_{uuid.uuid4().hex[:12]}",
                session_id=session.session_id,
                speaker=Speaker.AGENT,
                content=reply_text,
                created_at=services.clock.now(),
                language=session.active_language,
                metadata={
                    "iterations": iterations,
                    "tool_calls": [item.name for item in collected],
                    "hit_iteration_limit": hit_limit,
                    # Who actually said this. A turn can be answered by the model or,
                    # when the model fails, by the deterministic agent -- and the two
                    # do not sound alike. Without this on the message there is no way
                    # to tell from the record which one spoke, or why.
                    **{
                        key: value
                        for key, value in (result.metadata if result else {}).items()
                        if key in ("provider", "model", "fallback", "fallback_reason")
                    },
                },
            ))

        # What the agent reported hearing. This is the path that works in all ten
        # languages: the model read the retailer's words, in whatever words those
        # were, and returned a typed value. The patterns above are the fast path and
        # the fallback for when nothing was reported -- notably the deterministic
        # agent, which has no model to ask.
        signal = tool_context.retailer_signal or {}

        if signal.get("has_stock_already"):
            # Everything the retailer named, plus everything this turn raised with
            # them. They can see the shelf; the system cannot.
            stocked = [
                sku for sku in (
                    list(signal.get("about_sku_ids") or [])
                    + list(tool_context.raised_skus)
                    + list(answered_offers)
                )
                if sku
            ]
            if stocked:
                session.record_decline(stocked, now=services.clock.now())
            answered_offers = []

        if signal.get("wants_to_end_call"):
            hanging_up = True
        if signal.get("not_the_retailer") and not session.identity_confirmed:
            wrong_number = True

        if wrong_number and session.status in _STILL_SELLING:
            # Same backstop, different ending. The agent apologised nicely and left
            # the session IDENTIFYING: nobody is on the line, and the record says the
            # call is still being worked. There is no retailer here, so the call is
            # over whether or not the model said so.
            session.outcome = CallOutcome.WRONG_RETAILER
            session.status = ConversationStatus.COMPLETED
            session.ended_at = services.clock.now()

        if hanging_up and not session.status.is_terminal:
            # The backstop. The agent was told to call ``end_call`` and may well have
            # written a perfectly good goodbye without calling it -- which leaves the
            # retailer gone and the session reading ACTIVE forever. Someone said to
            # put the phone down, so the call is over whatever the model did. Only
            # states where the call is still being worked are overridden: a callback
            # or an escalation already recorded its own ending.
            if session.status in _STILL_SELLING:
                draft = await services.order_repository.active_draft_for_session(
                    session.session_id
                )
                outcome = (
                    CallOutcome.ABANDONED
                    if draft is not None and draft.lines
                    else CallOutcome.NO_ORDER_REFUSED
                )
                session.outcome = outcome
                session.status = _OUTCOME_STATUS[outcome]
                session.ended_at = services.clock.now()

        if (
            consent.kind is ConsentKind.REFUSED
            and not forced_pitch
            and not order_has_lines
            and session.status in _STILL_SELLING
            and _nothing_but_a_refusal(utterance)
        ):
            # The third backstop, and the one a live model needed. A refusal is met
            # with one named product, and if that is refused, with one product they do
            # not stock -- both of those set ``forced_pitch`` and are not this branch.
            # Reaching here means a no arrived with both chances already spent, an
            # empty cart, and nothing else in the sentence to answer. There is nothing
            # left to sell and nothing left to ask.
            #
            # Gemini kept the line open anyway: a courteous "theek hai ji, aur kuch
            # chahiye to bata dijiye" on a call where the retailer had said no three
            # times, leaving the session reading ACTIVE with no outcome. A fourth pitch
            # is what CS09 forbids and an endless call is worse than either, so the
            # ending is recorded here rather than asked for in the prompt. The model
            # still writes the goodbye; it no longer decides whether there is one.
            session.outcome = CallOutcome.NO_ORDER_REFUSED
            session.status = _OUTCOME_STATUS[CallOutcome.NO_ORDER_REFUSED]
            session.ended_at = services.clock.now()

        # Written on every turn rather than at hangup, because a call does not always
        # reach a hangup: a dropped line, a crash or an operator closing the tab must
        # not lose the refusal the retailer just gave.
        await self._remember_across_calls(session, offers_before, declines_before)

        session.updated_at = services.clock.now()
        saved = await services.conversations.save_session(session)

        return TurnOutcome(
            session=saved,
            reply=reply,
            tool_results=collected,
            iterations=iterations,
            consent_kind=consent.kind,
            status_refusal=status_refusal,
            hit_iteration_limit=hit_limit,
            language_switched=language_switched,
            order=await services.order_repository.active_draft_for_session(
                session.session_id
            ),
        )

    # --- consent ----------------------------------------------------------
    async def _apply_consent(
        self, session: ConversationSession, consent: Any, utterance: str
    ) -> dict[str, Any]:
        """Record consent, or explain why what was said did not amount to it.

        This runs before the agent sees anything, and the agent has no say in it. An
        ``AFFIRMED`` reading while a read-back is outstanding is the one and only route
        by which an order acquires consent.
        """
        hints: dict[str, Any] = {"retailer_consent_signal": consent.kind.value}

        if mentions_dnc_request(utterance):
            hints["dnc_request_detected"] = (
                "The retailer appears to be asking not to be called again. If that is "
                "what they mean, record it with set_do_not_call."
            )

        if session.status is not ConversationStatus.AWAITING_ORDER_CONFIRMATION:
            if consent.kind is ConsentKind.REFUSED:
                hints["refusal_detected"] = (
                    "The retailer declined. Acknowledge it, do not pitch again, and "
                    "ask only whether there is anything else or a better time."
                )
            return hints

        order = await self._services.order_repository.active_draft_for_session(
            session.session_id
        )
        if order is None or not order.lines:
            return hints

        if consent.kind is ConsentKind.AFFIRMED:
            try:
                await self._services.orders.confirm(
                    order,
                    snapshot_hash=order.snapshot_hash.value,
                    confirmed_text=utterance,
                )
            except MaricoError as error:
                hints["consent_not_recorded"] = error.user_safe_message
                return hints
            hints["consent_recorded"] = (
                "The retailer agreed to the order exactly as read back. You may now "
                "place it with submit_confirmed_order."
            )
            return hints

        if consent.kind is ConsentKind.QUALIFIED:
            hints["consent_qualified"] = (
                "They said yes but attached a change or a question: "
                f"{', '.join(consent.change_cues) or 'a quantity'}. This is not "
                "agreement to the order as read back. Deal with the change, then read "
                "the whole order back again."
            )
            return hints

        if consent.kind is ConsentKind.REFUSED:
            hints["consent_refused"] = (
                "They declined the order after the read-back. Do not place it. Ask "
                "whether they want to change something or leave it for now."
            )
        return hints

    # --- tool dispatch ----------------------------------------------------
    async def _dispatch(
        self,
        requests: list[ToolRequest],
        turn: TurnContext,
        adapter: InProcessToolAdapter,
        *,
        iteration: int,
    ) -> list[ToolResult]:
        results: list[ToolResult] = []
        allowed = set(turn.decision.allowed)

        for request in requests:
            if request.name not in allowed:
                # Refused at the boundary, with the policy's own reason, so the next
                # turn tells the agent what it has to do first rather than leaving it
                # to guess why the call vanished.
                reason = turn.decision.withheld.get(
                    request.name, "that tool is not available on this call"
                )
                from app.domain.exceptions import ToolNotAllowed

                error = ToolNotAllowed(
                    f"{request.name} is not available in "
                    f"{turn.agent_context.status.value}",
                    tool=request.name,
                )
                results.append(ToolResult(
                    call_id=request.call_id,
                    name=request.name,
                    success=False,
                    error_code=error.code,
                    user_safe_message=f"I cannot do that yet: {reason}.",
                ))
                continue

            results.append(await adapter.call_tool(
                request.name, request.arguments,
                call_id=request.call_id, iteration=iteration,
            ))

        return results

    # --- reply ------------------------------------------------------------
    def _reply_text(self, result: AgentTurnResult | None, *, hit_limit: bool) -> str:
        if hit_limit:
            # Truthful, and specifically not a conclusion. The retailer is told the
            # system did not finish rather than given an invented answer.
            return (
                "I am sorry, I am taking too long to work that out. Let me have a "
                "colleague call you back so we get it right."
            )
        if result is None:
            raise AgentUnavailable("the agent produced no turn result")
        if result.kind == "tool_calls" and result.tool_calls:
            # The agent asked for tools on a pass where it was given none, so it has
            # nothing to say. Better silence from this method than a fabricated line.
            return ""
        return (result.text or "").strip()


    async def _remember_across_calls(
        self,
        session: ConversationSession,
        offers_before: set[str],
        declines_before: set[str],
    ) -> None:
        """Carry this turn's offers and refusals past the end of the call.

        The session's own lists die with the call. A retailer called again three days
        later was pitched the product they had just refused -- the clearest possible
        signal that nobody was listening, and the thing that makes an automated caller
        feel automated. Only the delta is written, so a product recorded by two
        different paths in one turn still counts once.

        Dated with ``as_of``, the dataset's own today, because the cooling-off period
        is measured in days against the same calendar every other date in this system
        is judged against.
        """
        new_offers = [s for s in session.offered_skus if s not in offers_before]
        new_declines = [s for s in session.declined_skus if s not in declines_before]
        if not new_offers and not new_declines:
            return

        memory = self._services.suggestion_memory
        today = self._services.clock.as_of()
        if new_offers:
            await memory.record_offered(
                session.retailer_id, new_offers,
                on=today, session_id=session.session_id,
            )
        if new_declines:
            await memory.record_declined(
                session.retailer_id, new_declines,
                on=today, session_id=session.session_id,
            )


# The call is still being worked: nobody has recorded how it ended. Anything else --
# a scheduled callback, an escalation -- is already an ending, and must not be
# overwritten with "they refused".
_STILL_SELLING = frozenset({
    ConversationStatus.CREATED,
    ConversationStatus.IDENTIFYING,
    ConversationStatus.ACTIVE,
    ConversationStatus.AWAITING_CLARIFICATION,
    ConversationStatus.AWAITING_ORDER_CONFIRMATION,
})

_OUTCOME_STATUS = {
    CallOutcome.NO_ORDER_REFUSED: ConversationStatus.COMPLETED,
    CallOutcome.ABANDONED: ConversationStatus.CANCELLED,
    CallOutcome.WRONG_RETAILER: ConversationStatus.COMPLETED,
}


def _untried_new_product(
    session: ConversationSession, turn: TurnContext
) -> dict[str, Any] | None:
    """The best-ranked product they do not already buy and have not yet heard about.

    Declined products are already gone from the ranked list, so this only needs to
    skip what is currently on the table. Returns None once the new product has been
    offered, which is what bounds this to a single extra attempt.
    """
    offered = set(session.offered_skus)
    return next(
        (
            item for item in turn.agent_context.recommendations
            if item.get("type") != OpportunityType.REPLENISHMENT.value
            and item.get("sku_id") not in offered
        ),
        None,
    )


# Intents that are not business of their own: a refusal carrying only these is a
# refusal and nothing else. Anything outside this set -- a question about the market, a
# complaint, a callback request, an order -- has to be answered, and a call must not be
# closed underneath it however plainly the retailer also said no.
_JUST_A_REFUSAL = frozenset({
    Intent.REFUSAL,
    Intent.GREETING,
    Intent.IDENTITY_AFFIRM,
    Intent.UNKNOWN,
})


def _nothing_but_a_refusal(utterance: str) -> bool:
    """Whether this sentence is a no and nothing else.

    "Nahi, kuch bhi nahi chahiye" is. "Nahi, par market mein kya chal raha hai?" is
    not -- it declines and asks in the same breath, and the question is the part that
    matters. Ending the call on the first half would be the rudest possible reading of
    the second.
    """
    reading = detect_intents(utterance)
    return bool(reading.intents) and set(reading.intents) <= _JUST_A_REFUSAL


def _anything_pitched_yet(session: ConversationSession, turn: TurnContext) -> bool:
    """Whether a product has actually been *put to* the retailer on this call.

    Naming a product is not offering it. "Saffola Oats ka stock kaisa chal raha hai?"
    mentions one and asks a question; "Saffola Oats bhej dun?" proposes one and waits
    for an answer. Only the second gives a "no" something to be about, so only the
    second counts here -- which is why this reads the offer record the orchestrator
    keeps rather than scanning the transcript for names.

    A basket counts too: a retailer who has already put something in it has plainly
    been sold to.
    """
    if session.offered_skus or session.declined_skus:
        return True
    return bool(turn.order is not None and turn.order.lines)


def _last_agent_line(messages: Sequence[Any]) -> str:
    """What the agent said most recently, which is what the retailer is answering."""
    for message in reversed(list(messages)):
        if getattr(message, "speaker", None) is Speaker.AGENT:
            return str(getattr(message, "content", "") or "")
    return ""


def _products_named_in(
    reply: str, recommendations: list[dict[str, Any]]
) -> list[str]:
    """The ranked products this reply actually mentions.

    Matched on the display name the system itself produced, so this records what the
    agent put to the retailer rather than guessing at intent. A product named in a
    reply has been raised, whoever wrote the sentence -- which is what lets the same
    memory serve the model and the deterministic agent alike.
    """
    lowered = reply.lower()
    return [
        sku
        for recommendation in recommendations
        if (sku := str(recommendation.get("sku_id") or ""))
        and str(recommendation.get("display_name") or "").lower() in lowered
    ]


def build_orchestrator(
    services: Services, agent: AgentPort | None = None
) -> ConversationOrchestrator:
    from app.container import build_agent

    return ConversationOrchestrator(services, agent or build_agent(services.settings))
