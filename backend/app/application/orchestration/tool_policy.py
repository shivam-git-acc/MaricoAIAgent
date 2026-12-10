"""Which tools exist, from the model's point of view, on this turn.

Withholding a tool is stronger than instructing a model not to use it. Three rules
decide the offered set, in this order:

1. **Identity.** Before the person confirms they are from the outlet, nothing that
   touches the account is offered -- no history, no recommendations, no order editing
   (CS15).
2. **State.** ``submit_confirmed_order`` exists only in AWAITING_ORDER_CONFIRMATION;
   order editing does not exist once the call has reached a terminal state.
3. **Consent.** Even in AWAITING_ORDER_CONFIRMATION, submission is withheld until the
   order actually carries live consent bound to its current content. The orchestrator
   captures that consent from the retailer's own words, so a model cannot reach
   submission by asserting the retailer agreed.
4. **Assortment.** An order agreed to is not a call finished. While the ranked list
   still holds a product that has not been put to this retailer on this call,
   ``request_order_confirmation`` is withheld -- so the order cannot be read back until
   every suggestion has actually been asked. Which product, in what order, and how it is
   said all stay with the model; *that each one is asked* is not left to its judgement,
   because advice in a prompt loses to the pull of a full cart and a retailer saying
   yes. A product counts as asked once it has been offered, declined, or bought.

A withheld tool is not a silent failure: ``explain_withheld`` gives the reason, which
goes into the turn hints so the agent knows what it must do first.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.domain.enums import ConversationStatus
from app.infrastructure.mcp.tool_registry import TOOL_SPECS, TOOLS_BY_NAME

_TERMINAL_ONLY = frozenset({"end_call"})


@dataclass(frozen=True, slots=True)
class ToolDecision:
    allowed: tuple[str, ...]
    withheld: dict[str, str]

    def schemas(self) -> list[dict[str, Any]]:
        return [TOOLS_BY_NAME[name].to_schema() for name in self.allowed]


class ToolPolicy:
    def decide(
        self,
        *,
        status: ConversationStatus,
        identity_confirmed: bool,
        order_has_lines: bool,
        order_has_live_consent: bool,
        assortment_untried: str | None = None,
    ) -> ToolDecision:
        allowed: list[str] = []
        withheld: dict[str, str] = {}

        for spec in TOOL_SPECS:
            reason = self._withhold_reason(
                spec,
                status=status,
                identity_confirmed=identity_confirmed,
                order_has_lines=order_has_lines,
                order_has_live_consent=order_has_live_consent,
                assortment_untried=assortment_untried,
            )
            if reason is None:
                allowed.append(spec.name)
            else:
                withheld[spec.name] = reason

        return ToolDecision(allowed=tuple(allowed), withheld=withheld)

    def _withhold_reason(
        self,
        spec: Any,
        *,
        status: ConversationStatus,
        identity_confirmed: bool,
        order_has_lines: bool,
        order_has_live_consent: bool,
        assortment_untried: str | None = None,
    ) -> str | None:
        if status.is_terminal and spec.name not in _TERMINAL_ONLY:
            return "this call has ended"

        if spec.name == "confirm_retailer_identity" and identity_confirmed:
            return "identity is already confirmed for this call"

        if spec.requires_identity and not identity_confirmed:
            return (
                "the person on the call has not confirmed they are from this outlet; "
                "confirm identity first"
            )

        if spec.allowed_states and status not in spec.allowed_states:
            if spec.name == "submit_confirmed_order":
                return (
                    "no order has been read back yet; call "
                    "request_order_confirmation and take the retailer's agreement first"
                )
            return f"not available while the call is in {status.value}"

        if spec.name == "submit_confirmed_order" and not order_has_live_consent:
            return (
                "the retailer has not yet agreed to the order as it currently stands; "
                "read it back and wait for a clear yes"
            )

        if spec.name == "request_order_confirmation" and not order_has_lines:
            return "there is nothing in the order to read back yet"

        if spec.name == "request_order_confirmation" and assortment_untried:
            # Once the read-back is on the table the recommendation list is withheld
            # entirely, so every turn before it is the last chance to ask. One product
            # at a time; each one asked opens the gate a little further.
            return (
                f"{assortment_untried} is still on the ranked list and has not been "
                f"put to this retailer yet. Ask about it in one sentence with the "
                f"reason it is ranked, and call offer_product. A yes adds a line, a no "
                f"settles it -- either way the list gets shorter and the order is read "
                f"back once nothing is left to ask"
            )

        if spec.name in {"update_order_item", "remove_order_item"} and not order_has_lines:
            return "the order is empty, so there is no line to change"

        return None

    def explain_withheld(self, decision: ToolDecision, names: list[str]) -> list[str]:
        """Reasons for the tools worth telling the agent about.

        Only the ones it is likely to reach for. Listing all eleven reasons on an
        opening turn would be noise, and noise in a prompt is what makes a model stop
        reading it.
        """
        return [
            f"{name}: {decision.withheld[name]}"
            for name in names
            if name in decision.withheld
        ]


def consent_is_live(order: Any | None) -> bool:
    """Whether this order carries consent bound to its current content.

    Delegates to the aggregate rather than re-deriving the rule: the aggregate checks
    both that the hash still matches and that the status is one that can bear consent,
    so a REQUIRES_REVIEW order with a stored confirmation row reads as false.
    """
    return bool(order is not None and order.has_valid_confirmation)
