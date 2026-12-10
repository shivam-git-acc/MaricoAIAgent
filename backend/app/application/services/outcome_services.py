"""Services for the outcomes a call can have besides an order.

A call that ends without an order is not a failed call. Four of the nineteen scenarios
in the supplied Call_Scenarios sheet have no order as their *correct* outcome, and each
of them produces something worth keeping: a callback slot, an escalation, a market
observation, or a suppression request to honour.

The rule shared by all of them: the agent may tell the retailer the thing was recorded
only after the repository says it was. "I have noted that down" when nothing was written
is the same category of lie as "your order is placed" when it is not.
"""

from __future__ import annotations

import datetime as dt
import re
import uuid
from typing import Any

from app.application.ports.repositories import (
    ConversationRepository,
    OutcomeRepository,
    RetailerRepository,
)
from app.clock import IST, Clock
from app.domain.entities import (
    CallbackTask,
    DncAuditEntry,
    Escalation,
    MarketInsight,
)
from app.domain.enums import EscalationReason
from app.domain.exceptions import RetailerNotFound

# "5 baje", "after 5 PM", "17:00", "shaam ko", "kal subah"
_CLOCK_RE = re.compile(
    r"\b(?P<hour>\d{1,2})(?::(?P<minute>\d{2}))?\s*"
    r"(?P<meridiem>am|pm|a\.m\.|p\.m\.|baje|bje)?\b",
    re.I,
)
_PART_OF_DAY: dict[str, int] = {
    "morning": 10, "subah": 10, "subha": 10,
    "afternoon": 14, "dopahar": 14, "dopaher": 14,
    "evening": 17, "shaam": 17, "sham": 17, "saanjh": 17,
    "night": 20, "raat": 20,
}
_TOMORROW_WORDS = {"tomorrow", "kal", "kal ko", "next day"}


class CallbackService:
    def __init__(
        self, outcomes: OutcomeRepository, retailers: RetailerRepository, clock: Clock
    ) -> None:
        self._outcomes = outcomes
        self._retailers = retailers
        self._clock = clock

    def parse_requested_time(self, text: str) -> tuple[dt.datetime | None, str | None]:
        """Turn "call me after 5 PM" into a concrete slot, or admit it could not.

        Returns the raw phrase alongside the parsed time so a human picking the task up
        can see what the retailer actually said. An unparsed phrase is kept verbatim
        rather than dropped -- "sometime next week" is still useful to a sales rep.
        """
        raw = (text or "").strip()
        if not raw:
            return None, None

        lowered = raw.lower()
        base = self._clock.now_ist() if hasattr(self._clock, "now_ist") else self._clock.now()
        if base.tzinfo is None:
            base = base.replace(tzinfo=IST)
        day_offset = 1 if any(word in lowered for word in _TOMORROW_WORDS) else 0

        hour: int | None = None
        minute = 0
        for match in _CLOCK_RE.finditer(lowered):
            value = int(match.group("hour"))
            if not 1 <= value <= 24:
                continue
            meridiem = (match.group("meridiem") or "").lower()
            minute = int(match.group("minute") or 0)
            if meridiem.startswith("p") and value < 12:
                value += 12
            elif meridiem in {"baje", "bje"} and value <= 8:
                # "5 baje" in a trade context means 5 in the evening, not 5 a.m.
                value += 12
            hour = value
            break

        if hour is None:
            for word, default_hour in _PART_OF_DAY.items():
                if word in lowered:
                    hour = default_hour
                    break

        if hour is None:
            return None, raw

        hour = min(hour, 23)
        target = base.replace(hour=hour, minute=minute, second=0, microsecond=0)
        target += dt.timedelta(days=day_offset)
        if target <= base and day_offset == 0:
            target += dt.timedelta(days=1)   # the hour has passed; mean tomorrow
        return target, raw

    async def schedule(
        self,
        *,
        retailer_id: str,
        session_id: str,
        requested_text: str | None = None,
        note: str = "",
    ) -> CallbackTask:
        requested_time, raw = self.parse_requested_time(requested_text or "")
        task = CallbackTask(
            task_id=f"cb_{uuid.uuid4().hex[:12]}",
            retailer_id=retailer_id,
            session_id=session_id,
            requested_time=requested_time,
            requested_window_raw=raw,
            note=note or (requested_text or ""),
            status="PENDING",
            created_at=self._clock.now(),
        )
        return await self._outcomes.save_callback(task)

    async def list(self, *, limit: int = 50) -> list[CallbackTask]:
        return list(await self._outcomes.list_callbacks(limit=limit))


class EscalationService:
    def __init__(
        self,
        outcomes: OutcomeRepository,
        conversations: ConversationRepository,
        clock: Clock,
    ) -> None:
        self._outcomes = outcomes
        self._conversations = conversations
        self._clock = clock

    async def create(
        self,
        *,
        retailer_id: str,
        session_id: str,
        reason: EscalationReason,
        summary: str,
        include_transcript: bool = True,
    ) -> Escalation:
        """Create a human follow-up task.

        The recent transcript is attached because the whole point of an escalation is
        that a person picks it up: a complaint about a wrong delivery is useless to a
        sales rep without the retailer's own words.
        """
        context = ""
        if include_transcript:
            messages = await self._conversations.recent_messages(session_id, limit=12)
            context = "\n".join(
                f"{message.speaker.value}: {message.content}" for message in messages
            )

        escalation = Escalation(
            escalation_id=f"esc_{uuid.uuid4().hex[:12]}",
            retailer_id=retailer_id,
            session_id=session_id,
            reason=reason,
            summary=summary,
            context_snapshot=context[:8000],
            status="OPEN",
            created_at=self._clock.now(),
        )
        return await self._outcomes.save_escalation(escalation)

    async def list(self, *, limit: int = 50) -> list[Escalation]:
        return list(await self._outcomes.list_escalations(limit=limit))


class InsightService:
    """Capture a market observation from a call that produced no order (CS19).

    Not in the foundation pack's model. Added because a retailer saying "I am stocked
    up, a competitor is running a scheme" has given the business the single most useful
    thing on that call, and discarding it would waste the only output the call had.
    """

    def __init__(self, outcomes: OutcomeRepository, clock: Clock) -> None:
        self._outcomes = outcomes
        self._clock = clock

    async def record(
        self,
        *,
        retailer_id: str,
        session_id: str,
        category: str,
        note: str,
        mentioned_brands: tuple[str, ...] = (),
    ) -> MarketInsight:
        insight = MarketInsight(
            insight_id=f"ins_{uuid.uuid4().hex[:12]}",
            retailer_id=retailer_id,
            session_id=session_id,
            category=category or "GENERAL",
            note=note,
            mentioned_brands=mentioned_brands,
            created_at=self._clock.now(),
        )
        return await self._outcomes.save_insight(insight)

    async def list(self, *, limit: int = 50) -> list[MarketInsight]:
        return list(await self._outcomes.list_insights(limit=limit))


class DncService:
    """Honour an opt-out spoken during a call (CS16).

    The foundation pack treats Do_Not_Call as read-only reference data. Reading it is
    only half the obligation: a retailer who says "do not call me again" has to be
    removed from future campaigns, which means writing the flag.

    Every write produces an audit entry. Suppression is effectively irreversible from
    the retailer's point of view, and a flag that changes with no record of who asked
    is not defensible.
    """

    def __init__(
        self, retailers: RetailerRepository, clock: Clock
    ) -> None:
        self._retailers = retailers
        self._clock = clock

    async def set_do_not_call(
        self,
        *,
        retailer_id: str,
        value: bool,
        session_id: str | None,
        source: str,
        note: str = "",
    ) -> dict[str, Any]:
        preferences = await self._retailers.get_preferences(retailer_id)
        if preferences is None:
            raise RetailerNotFound(
                f"no preference record for {retailer_id!r}", retailer_id=retailer_id
            )

        previous = preferences.do_not_call
        if previous == value:
            return {
                "retailer_id": retailer_id,
                "do_not_call": value,
                "changed": False,
                "note": "already recorded; nothing to change",
            }

        audit = DncAuditEntry(
            entry_id=f"dnc_{uuid.uuid4().hex[:12]}",
            retailer_id=retailer_id,
            session_id=session_id,
            previous_value=previous,
            new_value=value,
            source=source,
            note=note,
            created_at=self._clock.now(),
        )
        written = await self._retailers.set_do_not_call(retailer_id, value, audit=audit)
        if not written:
            raise RetailerNotFound(retailer_id=retailer_id)

        return {
            "retailer_id": retailer_id,
            "do_not_call": value,
            "changed": True,
            "audit_entry_id": audit.entry_id,
            "note": (
                "recorded; this retailer will not be contacted by the calling workflow"
                if value else "do-not-call removed"
            ),
        }
