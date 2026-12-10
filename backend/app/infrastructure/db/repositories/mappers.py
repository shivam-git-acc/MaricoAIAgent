"""Row <-> entity translation.

Kept in one place so the shape of the mapping is auditable: every field that crosses
from the database into a domain object passes through here, and nothing else in the
application layer knows that SQLAlchemy exists.
"""

from __future__ import annotations

from app.domain.entities import (
    CallbackTask,
    ConversationEvent,
    ConversationMessage,
    ConversationSession,
    Escalation,
    InventorySnapshot,
    MarketInsight,
    Order,
    OrderConfirmation,
    OrderLine,
    Product,
    PurchaseRecord,
    Retailer,
    RetailerPreferences,
)
from app.domain.entities.retailer import CallingWindow
from app.domain.enums import (
    CallOutcome,
    ConversationStatus,
    EscalationReason,
    Language,
    OrderStatus,
    Speaker,
    StockStatus,
)
from app.domain.rules.opportunity_parser import parse_opportunity
from app.domain.value_objects import Money, SnapshotHash
from app.infrastructure.db import models


def to_product(row: models.ProductRow) -> Product:
    return Product(
        sku_id=row.sku_id,
        brand=row.brand,
        product_name=row.product_name,
        pack_size_raw=row.pack_size,
        category=row.category,
        mrp=Money(row.mrp_paise),
        billing_price=Money(row.billing_price_paise),
        selling_unit=row.selling_unit,
        moq_units=row.moq_units,
    )


def to_retailer(row: models.RetailerRow) -> Retailer:
    return Retailer(
        retailer_id=row.retailer_id,
        name=row.name,
        city=row.city,
        state=row.state,
        preferred_language=Language.parse(row.preferred_language),
        outlet_type=row.outlet_type,
        segment=row.segment,
        distributor_id=row.distributor_id,
        synthetic_contact_id=row.synthetic_contact_id,
        estimated_monthly_sales_inr=row.estimated_monthly_sales_inr,
    )


def to_preferences(
    row: models.PreferenceRow, catalogue: list[Product] | None = None
) -> RetailerPreferences:
    """Opportunity text is parsed here, at the boundary, so services receive a typed
    opportunity rather than a string to re-interpret."""
    return RetailerPreferences(
        retailer_id=row.retailer_id,
        preferred_calling_window=CallingWindow.parse(row.preferred_calling_window),
        preferred_language=Language.parse(row.preferred_language),
        preferred_brands=tuple(
            b.strip() for b in (row.preferred_brands or "").split(",") if b.strip()
        ),
        purchase_frequency_days=row.purchase_frequency_days,
        typical_order_value_inr=row.typical_order_value_inr,
        opportunity=parse_opportunity(row.cross_sell_opportunity_raw, catalogue or ()),
        do_not_call=row.do_not_call,
    )


def to_purchase_record(row: models.PurchaseHistoryRow) -> PurchaseRecord:
    return PurchaseRecord(
        transaction_id=row.transaction_id,
        retailer_id=row.retailer_id,
        sku_id=row.sku_id,
        order_date=row.order_date,
        last_order_quantity_units=row.last_order_quantity_units,
        previous_order_quantity_units=row.previous_order_quantity_units,
        average_monthly_quantity_units=row.average_monthly_quantity_units,
        days_since_last_order=row.days_since_last_order,
    )


def to_inventory(row: models.InventoryRow) -> InventorySnapshot:
    return InventorySnapshot(
        distributor_id=row.distributor_id,
        sku_id=row.sku_id,
        available_stock_units=row.available_stock_units,
        stock_status=StockStatus.parse(row.stock_status),
        last_updated=row.last_updated,
    )


def to_order(row: models.OrderRow) -> Order:
    """Rebuild the aggregate, including its confirmation.

    The confirmation is only attached when it matches the order's *current* snapshot
    hash. A consent recorded against a version that has since changed must not come back
    to life after a reload.
    """
    lines = [
        OrderLine(
            sku_id=item.sku_id,
            product_name=item.product_name,
            pack_size=item.pack_size,
            quantity_units=item.quantity_units,
            selling_unit=item.selling_unit,
            unit_price=Money(item.unit_price_paise),
            conversion_note=item.conversion_note,
        )
        for item in row.items
    ]
    order = Order(
        order_id=row.order_id,
        retailer_id=row.retailer_id,
        distributor_id=row.distributor_id,
        session_id=row.session_id,
        status=OrderStatus(row.status),
        lines=lines,
        created_at=row.created_at,
        updated_at=row.updated_at,
        confirmed_at=row.confirmed_at,
        submitted_at=row.submitted_at,
        idempotency_key=row.idempotency_key,
    )
    # Only re-attach consent in a state where consent is live. The rows themselves are
    # retained for audit regardless; see Order.has_valid_confirmation.
    current = order.snapshot_hash.value
    match = next(
        (
            c for c in reversed(row.confirmations)
            if c.snapshot_hash == current
            and order.status in (OrderStatus.CONFIRMED, OrderStatus.SUBMITTED)
        ),
        None,
    )
    if match is not None:
        order.confirmation = OrderConfirmation(
            snapshot_hash=SnapshotHash(match.snapshot_hash),
            confirmed_at=match.confirmed_at,
            source_message_id=match.source_message_id,
            confirmed_text=match.confirmed_text,
        )
    return order


def to_session(row: models.SessionRow) -> ConversationSession:
    return ConversationSession(
        session_id=row.session_id,
        retailer_id=row.retailer_id,
        distributor_id=row.distributor_id,
        status=ConversationStatus(row.status),
        channel=row.channel,
        preferred_language=Language.parse(row.preferred_language),
        active_language=Language.parse(row.active_language),
        identity_confirmed=row.identity_confirmed,
        current_order_id=row.current_order_id,
        outcome=CallOutcome(row.outcome) if row.outcome else None,
        pending_clarification=row.pending_clarification,
        pending_subject_sku=row.pending_subject_sku,
        offered_skus=list(row.offered_skus or []),
        declined_skus=list(row.declined_skus or []),
        created_at=row.created_at,
        updated_at=row.updated_at,
        ended_at=row.ended_at,
        dnc_override_reason=row.dnc_override_reason,
    )


def to_message(row: models.MessageRow) -> ConversationMessage:
    return ConversationMessage(
        message_id=row.message_id,
        session_id=row.session_id,
        speaker=Speaker(row.speaker),
        content=row.content,
        created_at=row.created_at,
        language=Language.parse(row.language) if row.language else None,
        metadata=row.message_metadata or {},
    )


def to_event(row: models.EventRow) -> ConversationEvent:
    return ConversationEvent(
        event_id=row.event_id,
        session_id=row.session_id,
        call_id=row.call_id,
        tool_name=row.tool_name,
        arguments=row.arguments or {},
        success=row.success,
        error_code=row.error_code,
        result_summary=row.result_summary,
        latency_ms=row.latency_ms,
        created_at=row.created_at,
        iteration=row.iteration,
    )


def to_callback(row: models.CallbackRow) -> CallbackTask:
    return CallbackTask(
        task_id=row.task_id,
        retailer_id=row.retailer_id,
        session_id=row.session_id or "",
        requested_time=row.requested_time,
        requested_window_raw=row.requested_window_raw,
        note=row.note,
        status=row.status,
        created_at=row.created_at,
    )


def to_escalation(row: models.EscalationRow) -> Escalation:
    return Escalation(
        escalation_id=row.escalation_id,
        retailer_id=row.retailer_id,
        session_id=row.session_id or "",
        reason=EscalationReason(row.reason),
        summary=row.summary,
        context_snapshot=row.context_snapshot,
        status=row.status,
        created_at=row.created_at,
    )


def to_insight(row: models.MarketInsightRow) -> MarketInsight:
    return MarketInsight(
        insight_id=row.insight_id,
        retailer_id=row.retailer_id,
        session_id=row.session_id or "",
        category=row.category,
        note=row.note,
        mentioned_brands=tuple(
            b.strip() for b in (row.mentioned_brands or "").split(",") if b.strip()
        ),
        created_at=row.created_at,
    )
