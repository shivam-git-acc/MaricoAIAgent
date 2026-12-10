"""Assembling the bounded snapshot an agent sees for one turn.

Bounded in three ways, each for a different reason:

*Size* -- a message window, a capped purchase summary, at most three recommendations.
 An unbounded context would grow until the model stopped reading the part that matters.

*Disclosure* -- before identity is confirmed the retailer-specific sections are simply
 absent. Not marked sensitive, not accompanied by an instruction to withhold them:
 absent. A model cannot leak what it was never given (CS15).

*Authority* -- the tool list comes from ``ToolPolicy``, and the hints say why anything
 the agent is likely to reach for is missing. Together these mean the agent is told
 what it can do rather than asked not to do what it cannot.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.application.orchestration.tool_policy import (
    ToolDecision,
    ToolPolicy,
    consent_is_live,
)
from app.application.ports.agent_port import AgentContext, ToolResult
from app.container import Services
from app.domain.entities import ConversationSession
from app.domain.enums import ConversationStatus, OpportunityType

MESSAGE_WINDOW = 14
PURCHASE_SUMMARY_LIMIT = 10
# Past this many messages the assortment gate stops applying. A gate that can hold a
# call open indefinitely is worse than an unasked question: if the agent has had this
# much of a conversation and still not worked through the ranked list, one more withheld
# read-back will not fix it, and the retailer should not be kept on the line for it. The
# gate is a nudge with a hard end, not a condition for closing. Three products, asked
# one at a time, fit inside this comfortably.
ASSORTMENT_GATE_MESSAGE_CEILING = 14
# How many products one call may be held open to ask about. The ranked list is a
# top-three *window* over a larger candidate pool, and a declined product is dropped
# from it -- so "ask about everything ranked" would refill as fast as it emptied and
# never terminate. This is the real obligation: three things asked, then the order is
# read back whatever is left unasked. It matches the max_recommendations cap, which is
# what the console shows and what the business-logic note describes.
SUGGESTIONS_PER_CALL = 3

# Tools the agent most often reaches for too early. Only these get an explanation when
# withheld; listing every withheld tool would bury the one that matters.
_HINT_TOOLS = [
    "submit_confirmed_order",
    "request_order_confirmation",
    "get_recommendations",
    "add_order_item",
]


@dataclass(frozen=True, slots=True)
class TurnContext:
    """An ``AgentContext`` plus what the orchestrator itself needs to act on."""

    agent_context: AgentContext
    decision: ToolDecision
    order: Any | None
    retailer_context: Any
    resting_suggestions: dict[str, int] = field(default_factory=dict)
    """SKUs kept out of today's ranking by an earlier call's refusal, and the days left.

    Deliberately not on ``AgentContext``: the agent is not told what was withheld,
    because a model that can see a suppressed product is a model that can mention it.
    It is here so the orchestrator can log the decision and the console can explain an
    absence -- "declined twice, back in 34 days" is a rule, an unexplained gap is a bug.
    """


class ContextBuilder:
    def __init__(self, services: Services, policy: ToolPolicy | None = None) -> None:
        self._services = services
        self._policy = policy or ToolPolicy()

    async def build(
        self,
        session: ConversationSession,
        *,
        tool_results: list[ToolResult] | None = None,
        extra_hints: dict[str, Any] | None = None,
    ) -> TurnContext:
        services = self._services
        disclose = session.may_disclose_account_data

        retailer_context = await services.retailer_context.get(
            session.retailer_id, with_history=disclose
        )

        # The draft is read, never created: a call that never reaches an order should
        # leave no order rows behind.
        order = await services.order_repository.active_draft_for_session(
            session.session_id
        )

        recommendations: list[dict[str, Any]] = []
        resting: dict[str, int] = {}
        if disclose and session.status is not ConversationStatus.AWAITING_ORDER_CONFIRMATION:
            # Not while a read-back is on the table: offering something new mid-
            # confirmation is how an agent talks a retailer out of an order they had
            # already agreed to.
            candidates = await services.recommendations.for_retailer(retailer_context)
            # A product they have already turned down on this call is removed here,
            # not flagged to the agent and left to its discretion. Nothing an agent
            # cannot see can be pitched again, however long the call runs and however
            # far the refusal has scrolled out of its message window -- and dropping
            # it makes the context smaller rather than larger.
            # Two memories, one filter. ``declined_skus`` is this call: they said no
            # ten minutes ago. ``resting`` is every call before it -- a refusal that
            # survived the session it was given in, because a retailer who has turned
            # Livon down twice does not want to be asked a third time next week, and
            # an agent that asks anyway is the reason telecalls get hung up on. How
            # long each refusal rests is a domain rule, not a query.
            resting = await services.suggestion_memory.suppressed(
                session.retailer_id, as_of=services.clock.as_of()
            )
            declined = set(session.declined_skus) | set(resting)
            recommendations = [
                item.to_dict() for item in candidates if item.sku_id not in declined
            ]

        messages = await services.conversations.recent_messages(
            session.session_id, limit=MESSAGE_WINDOW
        )

        owed = _unoffered_recommendation(
            recommendations,
            session,
            len(messages),
            in_cart={line.sku_id for line in (order.lines if order else [])},
        )

        decision = self._policy.decide(
            status=session.status,
            identity_confirmed=session.identity_confirmed,
            order_has_lines=bool(order and order.lines),
            order_has_live_consent=consent_is_live(order),
            assortment_untried=(
                str(owed.get("display_name") or owed["sku_id"]) if owed else None
            ),
        )

        order_payload = (
            await services.orders.to_dict(order, include_validation=True)
            if order is not None and order.lines
            else None
        )

        hints = self._hints(
            session=session,
            retailer_context=retailer_context,
            order=order,
            decision=decision,
        )
        if owed is not None:
            # Named, not left to be re-derived. The agents cannot see what this call has
            # already offered or had refused; the server can, and sending one answer
            # keeps both agents asking about the same product.
            #
            # The display name only -- deliberately no SKU code. The first version of
            # this hint carried one, and a live call added *that* SKU to the order for a
            # quantity the retailer had just given for a different product: the model
            # said "Aloe Vera 10 piece added" and billed them for Saffola Honey. A hint
            # about what to ask next must not put an order-ready identifier in reach of
            # the line being written now. The ranked list already carries sku_id for
            # whichever product actually gets agreed to.
            hints["ask_about_next"] = (
                f"{owed.get('display_name') or owed['sku_id']} -- ask about this one "
                f"after the current line is settled. It has not been agreed to: do not "
                f"add it to the order until they say yes to it."
            )
        purchase_summary = retailer_context.purchase_summary(
            disclose=disclose, limit=PURCHASE_SUMMARY_LIMIT
        )

        if session.status is ConversationStatus.AWAITING_ORDER_CONFIRMATION:
            # The list is absent above, and silence about *why* reads as "there is
            # nothing to say". A retailer who asks what else is moving got "ji, note kar
            # liya" back, because the agent had no ranked list in front of it and no
            # reason to think it could go and get one.
            hints["ranked_list_held_back"] = (
                "The ranked list is not in this briefing because a read-back is on the "
                "table and volunteering something new here talks retailers out of "
                "orders they have already agreed to. It is withheld from you, not from "
                "the call: if they ask what else is selling, call get_recommendations "
                "and answer them properly. Anything they add afterwards voids the "
                "agreement and needs a fresh read-back, which is correct."
            )

        if session.declined_skus:
            # The ranked list no longer holds these, but the purchase-history table
            # still does, so one line keeps them from being pitched out of that
            # instead. Names, not codes: it is read by something that speaks.
            declined = set(session.declined_skus)
            names = [
                str(row.get("product") or row.get("sku_id"))
                for row in purchase_summary
                if row.get("sku_id") in declined
            ]
            hints["already_declined_this_call"] = (
                ", ".join(names) or ", ".join(session.declined_skus)
            )

        if extra_hints:
            hints.update(extra_hints)

        agent_context = AgentContext(
            session_id=session.session_id,
            retailer_id=session.retailer_id,
            status=session.status,
            active_language=session.active_language,
            preferred_language=session.preferred_language,
            identity_confirmed=session.identity_confirmed,
            retailer_profile=retailer_context.profile_dict(disclose=disclose),
            purchase_summary=purchase_summary,
            recommendations=recommendations,
            draft_order=order_payload,
            pending_clarification=session.pending_clarification,
            messages=list(messages),
            allowed_tools=decision.schemas(),
            tool_results=list(tool_results or []),
            turn_hints=hints,
        )
        return TurnContext(
            agent_context=agent_context,
            decision=decision,
            order=order,
            retailer_context=retailer_context,
            resting_suggestions=resting,
        )

    def _hints(
        self,
        *,
        session: ConversationSession,
        retailer_context: Any,
        order: Any | None,
        decision: ToolDecision,
    ) -> dict[str, Any]:
        """Facts about this turn that the agent would otherwise have to infer.

        Everything here is derived server-side. The alternative -- letting the model
        work out from the transcript whether consent is still live -- is exactly the
        inference that must not be left to it.
        """
        hints: dict[str, Any] = {
            "as_of_date": self._services.clock.as_of().isoformat(),
            "conversation_state": session.status.value,
            "identity_confirmed": session.identity_confirmed,
            "withheld_tools": self._policy.explain_withheld(decision, _HINT_TOOLS),
        }

        if not session.identity_confirmed:
            hints["priority"] = (
                "Confirm you are speaking to someone from this outlet before "
                "discussing anything about the account."
            )

        eligibility = retailer_context.eligibility
        if not eligibility.callable:
            hints["do_not_call"] = (
                "This retailer is on the do-not-call list. This call should not be "
                "happening; close it politely."
            )
        elif eligibility.within_calling_window is False:
            # Tri-state: None means the retailer has no stated window, which is not the
            # same as calling outside one. Only an explicit False warrants the hint.
            hints["calling_window"] = (
                "It is outside this retailer's preferred calling window. Ask whether "
                "now is a good time before starting a pitch."
            )
        if eligibility.warnings:
            hints["eligibility_warnings"] = list(eligibility.warnings)

        if order is not None and order.lines:
            hints["draft_line_count"] = len(order.lines)
            hints["draft_total_inr"] = order.subtotal.to_display()
            hints["consent_is_live"] = consent_is_live(order)
            if session.status is ConversationStatus.AWAITING_ORDER_CONFIRMATION:
                hints["awaiting_confirmation_of"] = order.snapshot_hash.short

        if session.pending_clarification:
            hints["unanswered_question"] = session.pending_clarification

        return hints


def _unoffered_recommendation(
    recommendations: list[dict[str, Any]],
    session: ConversationSession,
    message_count: int,
    in_cart: set[str] | None = None,
) -> dict[str, Any] | None:
    """The next ranked product this call has not yet put to the retailer.

    The whole ranked list, not just the new-to-them part. An order confirmed is not a
    call finished: the retailer is on the line, the basket is open, and every product
    the ranking put in front of this call is one the data says they are likely to take.
    Stopping after the first yes leaves the other two unasked, which is how a call that
    could have carried three lines carries one.

    Returns the ranked entry itself. Both agents are then told *which* product this
    call owes rather than each working it out again from the same list: the server knows
    what has been offered and declined on this call and they do not, and a second
    derivation is how the deterministic agent came to re-offer the product it had just
    been told no about.

    Four ways to owe nothing, all of which open the gate:

    * Nothing is ranked -- there is nothing left to ask about.
    * It has been offered. ``offered_skus`` is written by ``offer_product`` and by the
      orchestrator's own record of a pitch, so the attempt counts whether or not the
      retailer liked it. A refusal is an answer; the point is that it was asked.
    * It is already in the order. They did not just hear about it, they bought it.
    * Three products have already been put to them. That is the cap, and it is what
      makes this terminate: the ranked list is a window over a larger pool and refills
      as products are declined, so the obligation is counted in questions asked, not in
      list entries remaining.
    * The call has run long. The ceiling keeps this a nudge rather than a condition the
      model could fail to satisfy forever, and it is what guarantees every call can
      still reach a close.

    Declined products never reach here: the builder drops them from the ranked list
    before this sees it, so nothing is demanded twice.
    """
    if message_count >= ASSORTMENT_GATE_MESSAGE_CEILING:
        return None
    settled = set(session.offered_skus) | set(session.declined_skus) | (in_cart or set())
    if len(set(session.offered_skus) | set(session.declined_skus)) >= SUGGESTIONS_PER_CALL:
        # Three have been put to them. A fourth is no longer working the list, it is
        # pestering -- and the list would refill forever if this counted only what is
        # still ranked.
        return None
    return next(
        (item for item in recommendations if item.get("sku_id") not in settled),
        None,
    )
