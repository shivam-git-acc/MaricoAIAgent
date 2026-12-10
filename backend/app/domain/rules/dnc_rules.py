"""Call eligibility and do-not-call handling.

Two directions, and the foundation pack only models one of them.

**Reading** the flag gates call initiation. Three of the 100 retailers carry
``Do_Not_Call_Flag = Yes``: R001 (Sharma Traders, Jaipur), R025 (Ganesh Daily Needs,
Ahmedabad) and R082 (Patel Super Store, Lucknow). R001 is worth noticing -- it is the
retailer the challenge brief's own illustrative call addresses as "Sharma ji". A system
that reads the data refuses that call; a system that follows the script makes it.

**Writing** the flag honours an opt-out spoken during a call (Call_Scenarios CS16:
"Retailer says do not call again" -> "Do-not-call flag recorded"). The pack treats the
flag as read-only reference data, so this direction is added here. Writing a
suppression flag is consequential and effectively irreversible from the retailer's
point of view, so it always produces an audit entry recording who asked, when, and in
which session.

The calling window is deliberately *not* a block. Calling outside 17:00-19:00 is
discourteous, not prohibited, and hard-blocking it would make a demo impossible at the
wrong hour. It surfaces as a warning for the operator to weigh.
"""

from __future__ import annotations

import datetime as dt

from app.domain.entities.retailer import (
    CallEligibility,
    Retailer,
    RetailerPreferences,
)
from app.domain.exceptions import RetailerNotCallable


def evaluate_eligibility(
    retailer: Retailer,
    preferences: RetailerPreferences,
    *,
    now_local: dt.time | None = None,
) -> CallEligibility:
    """Decide whether the outbound workflow may call, and collect any advisories."""
    if preferences.do_not_call:
        return CallEligibility.blocked_dnc(retailer.retailer_id)

    warnings: list[str] = []
    within_window: bool | None = None
    window = preferences.preferred_calling_window

    if window is not None and now_local is not None:
        within_window = window.contains(now_local)
        if not within_window:
            warnings.append(
                f"Outside this retailer's preferred calling window ({window}). "
                f"Calling anyway is permitted but less likely to be welcome."
            )
    elif window is None:
        warnings.append("No preferred calling window recorded for this retailer.")

    return CallEligibility(
        retailer_id=retailer.retailer_id,
        callable=True,
        blocking_reason=None,
        warnings=tuple(warnings),
        within_calling_window=within_window,
    )


def require_callable(
    retailer: Retailer,
    preferences: RetailerPreferences,
    *,
    override_reason: str | None = None,
) -> CallEligibility:
    """Raise unless the retailer may be called.

    ``override_reason`` exists only so a product owner can exercise DNC behaviour in a
    simulated session. It is never a silent bypass: the caller must supply a reason, the
    session records it, and such a session is never represented as a real call.
    """
    eligibility = evaluate_eligibility(retailer, preferences)
    if eligibility.callable:
        return eligibility
    if override_reason:
        return CallEligibility(
            retailer_id=retailer.retailer_id,
            callable=True,
            blocking_reason=eligibility.blocking_reason,
            warnings=(
                f"DNC OVERRIDDEN for a simulated session: {override_reason}. "
                f"This is not a real outbound call.",
            ),
        )
    raise RetailerNotCallable(
        eligibility.blocking_reason or "retailer is not callable",
        retailer_id=retailer.retailer_id,
    )


# Phrases that constitute an opt-out request. Matched by the orchestrator against the
# retailer's own words; the decision to write the flag is never left to the model alone,
# and the agent must acknowledge the request rather than argue with it.
DNC_REQUEST_PHRASES: tuple[str, ...] = (
    "do not call", "don't call", "dont call", "stop calling", "never call",
    "remove my number", "take me off", "unsubscribe", "no more calls",
    "phone mat karo", "phone na karo", "call mat karo", "call na karo",
    "mat karna call", "dubara call mat", "aage call mat", "band karo",
    "number hata do", "number delete", "pareshan mat karo",
)


def mentions_dnc_request(text: str) -> bool:
    lowered = " ".join((text or "").lower().split())
    return any(phrase in lowered for phrase in DNC_REQUEST_PHRASES)
