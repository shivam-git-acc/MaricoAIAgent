"""Legal conversation transitions, and who is allowed to cause them.

The orchestrator asks this before moving a session. The agent may *propose* a status in
its turn result, but a proposal is checked here, so a model cannot move a call into
AWAITING_ORDER_CONFIRMATION without an order having actually been read back, or back
out of a terminal state to keep selling after the retailer refused.

Transitions driven by a tool are trusted, because a tool only reached that point by
passing the service layer's own checks: ``request_order_confirmation`` genuinely froze
a snapshot before it set the status.
"""

from __future__ import annotations

from app.domain.enums import ConversationStatus as S
from app.domain.exceptions import IllegalStateTransition

_TRANSITIONS: dict[S, frozenset[S]] = {
    S.CREATED: frozenset({S.IDENTIFYING, S.ACTIVE, S.BLOCKED, S.CANCELLED}),
    S.IDENTIFYING: frozenset({
        S.ACTIVE, S.AWAITING_CLARIFICATION, S.COMPLETED, S.CANCELLED,
        S.ESCALATION_REQUESTED, S.CALLBACK_REQUESTED,
    }),
    S.ACTIVE: frozenset({
        S.AWAITING_CLARIFICATION, S.AWAITING_ORDER_CONFIRMATION,
        S.CALLBACK_REQUESTED, S.ESCALATION_REQUESTED, S.COMPLETED, S.CANCELLED,
    }),
    S.AWAITING_CLARIFICATION: frozenset({
        S.ACTIVE, S.AWAITING_ORDER_CONFIRMATION, S.CALLBACK_REQUESTED,
        S.ESCALATION_REQUESTED, S.COMPLETED, S.CANCELLED,
    }),
    S.AWAITING_ORDER_CONFIRMATION: frozenset({
        # Back to ACTIVE when they amend after the read-back: the confirmation is void
        # and the order must be read again.
        S.ACTIVE, S.AWAITING_CLARIFICATION, S.CALLBACK_REQUESTED,
        S.ESCALATION_REQUESTED, S.COMPLETED, S.CANCELLED,
    }),
    S.CALLBACK_REQUESTED: frozenset({S.COMPLETED, S.ESCALATION_REQUESTED, S.CANCELLED}),
    S.ESCALATION_REQUESTED: frozenset({S.COMPLETED, S.CANCELLED}),
    S.COMPLETED: frozenset(),
    S.CANCELLED: frozenset(),
    S.BLOCKED: frozenset(),
}

# Statuses an agent may never put a session into by proposing them. Each is a claim
# about something that must have actually happened.
_AGENT_MAY_NOT_PROPOSE = frozenset({
    S.AWAITING_ORDER_CONFIRMATION,   # only request_order_confirmation freezes a snapshot
    S.CALLBACK_REQUESTED,            # only schedule_callback creates the task
    S.ESCALATION_REQUESTED,          # only create_escalation creates the task
    S.BLOCKED,                       # only the DNC check blocks a call
})


def is_legal(current: S, target: S) -> bool:
    if current is target:
        return True
    return target in _TRANSITIONS.get(current, frozenset())


def require_legal(current: S, target: S) -> None:
    if not is_legal(current, target):
        raise IllegalStateTransition(
            f"cannot move a conversation from {current.value} to {target.value}",
            current=current.value,
            target=target.value,
        )


def agent_may_propose(current: S, target: S) -> bool:
    """Whether the agent's proposed status may be honoured.

    The withheld statuses are not about trust in the model; they are about the status
    meaning something. AWAITING_ORDER_CONFIRMATION asserts a read-back happened, and
    the only thing that can truthfully assert that is the tool that did it.
    """
    if target in _AGENT_MAY_NOT_PROPOSE:
        return False
    return is_legal(current, target)


def resolve(
    current: S, proposed: S | None, *, source: str = "agent"
) -> tuple[S, str | None]:
    """The status to persist, and why a proposal was refused if it was.

    Refusing silently would be worse than refusing loudly: the reason goes back into
    the next turn's hints so the agent learns what it actually has to do first.
    """
    if proposed is None or proposed is current:
        return current, None

    if source == "agent" and not agent_may_propose(current, proposed):
        if proposed in _AGENT_MAY_NOT_PROPOSE:
            return current, (
                f"{proposed.value} cannot be set by asserting it; it follows from the "
                f"tool that performs the action"
            )
        return current, (
            f"{current.value} cannot move to {proposed.value}"
        )

    if not is_legal(current, proposed):
        return current, f"{current.value} cannot move to {proposed.value}"
    return proposed, None
