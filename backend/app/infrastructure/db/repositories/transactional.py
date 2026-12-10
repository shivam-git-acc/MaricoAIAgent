"""Repositories for state the application writes: orders, conversations, outcomes."""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence

from sqlalchemy import delete as sa_delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.domain.entities import (
    CallbackTask,
    ConversationEvent,
    ConversationMessage,
    ConversationSession,
    Escalation,
    MarketInsight,
    Order,
)
from app.domain.enums import OrderStatus
from app.infrastructure.db import models
from app.infrastructure.db.repositories import mappers


class SqlOrderRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, order_id: str) -> Order | None:
        row = await self._session.get(models.OrderRow, order_id)
        return mappers.to_order(row) if row else None

    async def save(self, order: Order) -> Order:
        """Persist the aggregate. Lines are rewritten wholesale.

        An order is small -- a handful of lines -- so replacing them is simpler and
        safer than diffing, and it cannot leave a stale line behind after a removal.
        """
        row = await self._session.get(models.OrderRow, order.order_id)
        if row is None:
            row = models.OrderRow(
                order_id=order.order_id,
                retailer_id=order.retailer_id,
                distributor_id=order.distributor_id,
                session_id=order.session_id,
                status=order.status.value,
                # Initialised explicitly: a freshly flushed row would otherwise try to
                # lazy-load these from a sync context and raise MissingGreenlet.
                items=[],
                confirmations=[],
            )
            self._session.add(row)
            await self._session.flush()

        row.status = order.status.value
        row.subtotal_paise = order.subtotal.paise
        row.snapshot_hash = order.snapshot_hash.value if order.lines else None
        row.confirmed_at = order.confirmed_at
        row.submitted_at = order.submitted_at
        if order.idempotency_key:
            row.idempotency_key = order.idempotency_key

        # Bulk delete rather than iterating the collection: one statement, and it does
        # not require the relationship to be loaded.
        await self._session.execute(
            sa_delete(models.OrderItemRow).where(
                models.OrderItemRow.order_id == order.order_id
            )
        )
        await self._session.flush()

        for line in order.lines:
            self._session.add(models.OrderItemRow(
                order_id=order.order_id,
                sku_id=line.sku_id,
                product_name=line.product_name,
                pack_size=line.pack_size,
                quantity_units=line.quantity_units,
                selling_unit=line.selling_unit,
                unit_price_paise=line.unit_price.paise,
                line_total_paise=line.line_total.paise,
                conversion_note=line.conversion_note,
            ))
        await self._session.flush()
        # Refresh explicitly, naming both the relationships and the server-maintained
        # timestamp columns. A flush expires server-default and onupdate columns, and
        # an expired attribute read outside a greenlet context raises MissingGreenlet
        # rather than silently lazy-loading.
        await self._session.refresh(
            row, ["items", "confirmations", "created_at", "updated_at"]
        )
        return mappers.to_order(row)

    async def record_confirmation(
        self, order_id: str, snapshot_hash: str, *, source_message_id: str | None,
        confirmed_text: str | None, confirmed_at: dt.datetime,
    ) -> bool:
        """Insert the consent row. Returns False if this exact consent already exists.

        The unique constraint on (order_id, snapshot_hash) makes a repeated confirmation
        a no-op rather than a second consent, which is what keeps submission idempotent
        when a retailer says "haan" twice or a request is retried.
        """
        statement = (
            pg_insert(models.ConfirmationRow)
            .values(
                order_id=order_id,
                snapshot_hash=snapshot_hash,
                source_message_id=source_message_id,
                confirmed_text=confirmed_text,
                confirmed_at=confirmed_at,
            )
            .on_conflict_do_nothing(
                index_elements=["order_id", "snapshot_hash"]
            )
            .returning(models.ConfirmationRow.id)
        )
        inserted = await self._session.scalar(statement)
        await self._session.flush()
        return inserted is not None

    async def find_submitted_by_idempotency_key(self, key: str) -> Order | None:
        row = await self._session.scalar(
            select(models.OrderRow).where(models.OrderRow.idempotency_key == key)
        )
        return mappers.to_order(row) if row else None

    async def active_draft_for_session(self, session_id: str) -> Order | None:
        """The one open draft for a session. A submitted order is never returned here,
        so later conversation cannot reach back into an order already placed."""
        row = await self._session.scalar(
            select(models.OrderRow)
            .where(
                models.OrderRow.session_id == session_id,
                models.OrderRow.status.in_([
                    OrderStatus.DRAFT.value,
                    OrderStatus.PENDING_CONFIRMATION.value,
                    OrderStatus.CONFIRMED.value,
                    OrderStatus.REQUIRES_REVIEW.value,
                ]),
            )
            .order_by(models.OrderRow.created_at.desc())
        )
        return mappers.to_order(row) if row else None

    async def for_retailer(self, retailer_id: str, *, limit: int = 20) -> Sequence[Order]:
        rows = await self._session.scalars(
            select(models.OrderRow)
            .where(models.OrderRow.retailer_id == retailer_id)
            .order_by(models.OrderRow.created_at.desc())
            .limit(limit)
        )
        return [mappers.to_order(row) for row in rows]

    async def recent(self, *, limit: int = 50) -> Sequence[Order]:
        rows = await self._session.scalars(
            select(models.OrderRow)
            .order_by(models.OrderRow.created_at.desc())
            .limit(limit)
        )
        return [mappers.to_order(row) for row in rows]


class SqlConversationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_session(self, session_id: str) -> ConversationSession | None:
        row = await self._session.get(models.SessionRow, session_id)
        return mappers.to_session(row) if row else None

    async def save_session(self, session: ConversationSession) -> ConversationSession:
        row = await self._session.get(models.SessionRow, session.session_id)
        if row is None:
            row = models.SessionRow(
                session_id=session.session_id,
                retailer_id=session.retailer_id,
                distributor_id=session.distributor_id,
                status=session.status.value,
                channel=session.channel,
                preferred_language=session.preferred_language.value,
                active_language=session.active_language.value,
            )
            self._session.add(row)

        row.status = session.status.value
        row.active_language = session.active_language.value
        row.identity_confirmed = session.identity_confirmed
        row.current_order_id = session.current_order_id
        row.outcome = session.outcome.value if session.outcome else None
        row.pending_clarification = session.pending_clarification
        row.pending_subject_sku = session.pending_subject_sku
        row.offered_skus = list(session.offered_skus)
        row.declined_skus = list(session.declined_skus)
        row.dnc_override_reason = session.dnc_override_reason
        row.ended_at = session.ended_at
        await self._session.flush()
        # created_at and updated_at are database-side (server_default / onupdate), so
        # the flush expires them. Reading them without this refresh raises
        # MissingGreenlet, because the mapper would trigger lazy IO outside the
        # greenlet that owns the async connection.
        await self._session.refresh(row, ["created_at", "updated_at"])
        return mappers.to_session(row)

    async def append_message(self, message: ConversationMessage) -> ConversationMessage:
        row = models.MessageRow(
            message_id=message.message_id,
            session_id=message.session_id,
            speaker=message.speaker.value,
            content=message.content,
            language=message.language.value if message.language else None,
            message_metadata=dict(message.metadata) or None,
            created_at=message.created_at,
        )
        self._session.add(row)
        await self._session.flush()
        return mappers.to_message(row)

    async def recent_messages(
        self, session_id: str, *, limit: int = 20
    ) -> Sequence[ConversationMessage]:
        """Returns the newest ``limit`` messages in chronological order.

        Bounded because the agent context has a size budget; chronological because a
        transcript handed to a model in reverse reliably confuses it.
        """
        rows = list(await self._session.scalars(
            select(models.MessageRow)
            .where(models.MessageRow.session_id == session_id)
            .order_by(models.MessageRow.seq.desc())
            .limit(limit)
        ))
        return [mappers.to_message(row) for row in reversed(rows)]

    async def append_event(self, event: ConversationEvent) -> ConversationEvent:
        row = models.EventRow(
            event_id=event.event_id,
            session_id=event.session_id,
            call_id=event.call_id,
            tool_name=event.tool_name,
            arguments=dict(event.arguments) or None,
            success=event.success,
            error_code=event.error_code,
            result_summary=event.result_summary[:4000],
            latency_ms=event.latency_ms,
            iteration=event.iteration,
            created_at=event.created_at,
        )
        self._session.add(row)
        await self._session.flush()
        return mappers.to_event(row)

    async def events(
        self, session_id: str, *, limit: int = 100
    ) -> Sequence[ConversationEvent]:
        rows = await self._session.scalars(
            select(models.EventRow)
            .where(models.EventRow.session_id == session_id)
            .order_by(models.EventRow.seq)
            .limit(limit)
        )
        return [mappers.to_event(row) for row in rows]


class SqlOutcomeRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def save_callback(self, task: CallbackTask) -> CallbackTask:
        row = models.CallbackRow(
            task_id=task.task_id,
            retailer_id=task.retailer_id,
            session_id=task.session_id or None,
            requested_time=task.requested_time,
            requested_window_raw=task.requested_window_raw,
            note=task.note,
            status=task.status,
            created_at=task.created_at,
        )
        self._session.add(row)
        await self._session.flush()
        return mappers.to_callback(row)

    async def save_escalation(self, escalation: Escalation) -> Escalation:
        row = models.EscalationRow(
            escalation_id=escalation.escalation_id,
            retailer_id=escalation.retailer_id,
            session_id=escalation.session_id or None,
            reason=escalation.reason.value,
            summary=escalation.summary,
            context_snapshot=escalation.context_snapshot,
            status=escalation.status,
            created_at=escalation.created_at,
        )
        self._session.add(row)
        await self._session.flush()
        return mappers.to_escalation(row)

    async def save_insight(self, insight: MarketInsight) -> MarketInsight:
        row = models.MarketInsightRow(
            insight_id=insight.insight_id,
            retailer_id=insight.retailer_id,
            session_id=insight.session_id or None,
            category=insight.category,
            note=insight.note,
            mentioned_brands=", ".join(insight.mentioned_brands),
            created_at=insight.created_at,
        )
        self._session.add(row)
        await self._session.flush()
        return mappers.to_insight(row)

    async def list_callbacks(self, *, limit: int = 50) -> Sequence[CallbackTask]:
        rows = await self._session.scalars(
            select(models.CallbackRow)
            .order_by(models.CallbackRow.created_at.desc()).limit(limit)
        )
        return [mappers.to_callback(row) for row in rows]

    async def list_escalations(self, *, limit: int = 50) -> Sequence[Escalation]:
        rows = await self._session.scalars(
            select(models.EscalationRow)
            .order_by(models.EscalationRow.created_at.desc()).limit(limit)
        )
        return [mappers.to_escalation(row) for row in rows]

    async def list_insights(self, *, limit: int = 50) -> Sequence[MarketInsight]:
        rows = await self._session.scalars(
            select(models.MarketInsightRow)
            .order_by(models.MarketInsightRow.created_at.desc()).limit(limit)
        )
        return [mappers.to_insight(row) for row in rows]


class LocalOrderSubmissionAdapter:
    """Stands in for a distributor OMS by persisting locally.

    The idempotency check is the part that will survive contact with a real OMS: a
    retried submit returns the original order rather than creating a second one,
    because a duplicate order is a real financial event for the retailer.
    """

    def __init__(self, session: AsyncSession, orders: SqlOrderRepository) -> None:
        self._session = session
        self._orders = orders

    @property
    def provider_name(self) -> str:
        return "local-simulated-oms"

    async def submit(self, order: Order, *, idempotency_key: str):
        from app.application.ports.order_submission_port import SubmissionResult

        existing = await self._orders.find_submitted_by_idempotency_key(idempotency_key)
        if existing is not None and existing.order_id != order.order_id:
            return SubmissionResult(
                success=True, external_order_id=existing.order_id,
                status=existing.status.value, was_duplicate=True,
                message="this submission was already processed",
            )
        try:
            order.idempotency_key = idempotency_key
            saved = await self._orders.save(order)
        except IntegrityError as error:
            return SubmissionResult(
                success=False, status="FAILED",
                message=f"order could not be persisted: {error.__class__.__name__}",
            )
        return SubmissionResult(
            success=True, external_order_id=saved.order_id, status=saved.status.value
        )
