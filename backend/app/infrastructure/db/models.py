"""SQLAlchemy models.

These are persistence records, not domain objects. Repositories translate between the
two so that domain code never imports SQLAlchemy and can be unit-tested without a
database -- which is why the 200 unit tests run in under a second with no Postgres.

Money is stored as integer paise, matching the Money value object. Storing rupees as
NUMERIC would work, but two representations of money in one system eventually disagree.

Source identifiers from the workbook (Transaction_ID, Synthetic_Contact_ID) are
preserved for traceability back to the supplied file.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Sequence,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    type_annotation_map = {dict[str, Any]: JSON}


def _ts() -> Mapped[dt.datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)


# --- master data --------------------------------------------------------------
class RetailerRow(Base):
    __tablename__ = "retailers"

    retailer_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    city: Mapped[str] = mapped_column(String(80), nullable=False)
    state: Mapped[str] = mapped_column(String(80), nullable=False)
    preferred_language: Mapped[str] = mapped_column(String(32), nullable=False)
    outlet_type: Mapped[str] = mapped_column(String(48), nullable=False)
    segment: Mapped[str] = mapped_column(String(48), nullable=False)
    distributor_id: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    synthetic_contact_id: Mapped[str] = mapped_column(String(48), nullable=False)
    estimated_monthly_sales_inr: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[dt.datetime] = _ts()

    preferences: Mapped[PreferenceRow | None] = relationship(
        back_populates="retailer", uselist=False, lazy="selectin"
    )


class PreferenceRow(Base):
    __tablename__ = "retailer_preferences"

    retailer_id: Mapped[str] = mapped_column(
        String(16), ForeignKey("retailers.retailer_id", ondelete="CASCADE"),
        primary_key=True,
    )
    preferred_calling_window: Mapped[str | None] = mapped_column(String(32))
    preferred_language: Mapped[str] = mapped_column(String(32), nullable=False)
    preferred_brands: Mapped[str] = mapped_column(String(240), nullable=False, default="")
    purchase_frequency_days: Mapped[int] = mapped_column(Integer, nullable=False)
    typical_order_value_inr: Mapped[int] = mapped_column(Integer, nullable=False)
    cross_sell_opportunity_raw: Mapped[str] = mapped_column(String(240), default="")
    do_not_call: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(),
        nullable=False,
    )

    retailer: Mapped[RetailerRow] = relationship(back_populates="preferences")


class ProductRow(Base):
    __tablename__ = "products"

    sku_id: Mapped[str] = mapped_column(String(16), primary_key=True)
    brand: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    product_name: Mapped[str] = mapped_column(String(160), nullable=False, index=True)
    pack_size: Mapped[str] = mapped_column(String(32), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    mrp_paise: Mapped[int] = mapped_column(Integer, nullable=False)
    billing_price_paise: Mapped[int] = mapped_column(Integer, nullable=False)
    selling_unit: Mapped[str] = mapped_column(String(32), nullable=False)
    moq_units: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[dt.datetime] = _ts()

    __table_args__ = (
        # Name alone is not identity: five names span several packs.
        UniqueConstraint("product_name", "pack_size", name="uq_product_name_pack"),
    )


class PurchaseHistoryRow(Base):
    __tablename__ = "purchase_history"

    transaction_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    retailer_id: Mapped[str] = mapped_column(
        String(16), ForeignKey("retailers.retailer_id", ondelete="CASCADE"),
        nullable=False,
    )
    sku_id: Mapped[str] = mapped_column(
        String(16), ForeignKey("products.sku_id", ondelete="CASCADE"), nullable=False
    )
    order_date: Mapped[dt.date] = mapped_column(Date, nullable=False)
    last_order_quantity_units: Mapped[int] = mapped_column(Integer, nullable=False)
    previous_order_quantity_units: Mapped[int] = mapped_column(Integer, nullable=False)
    average_monthly_quantity_units: Mapped[int] = mapped_column(Integer, nullable=False)
    days_since_last_order: Mapped[int] = mapped_column(Integer, nullable=False)

    __table_args__ = (
        Index("ix_purchase_history_retailer_sku", "retailer_id", "sku_id"),
        # One standing position per retailer-SKU: the supplied file has no duplicates.
        UniqueConstraint("retailer_id", "sku_id", name="uq_purchase_retailer_sku"),
    )


class InventoryRow(Base):
    __tablename__ = "inventory_snapshots"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    distributor_id: Mapped[str] = mapped_column(String(16), nullable=False)
    sku_id: Mapped[str] = mapped_column(
        String(16), ForeignKey("products.sku_id", ondelete="CASCADE"), nullable=False
    )
    available_stock_units: Mapped[int] = mapped_column(Integer, nullable=False)
    stock_status: Mapped[str] = mapped_column(String(24), nullable=False)
    last_updated: Mapped[dt.date] = mapped_column(Date, nullable=False)

    __table_args__ = (
        # Inventory identity is the pair, never the SKU alone.
        UniqueConstraint("distributor_id", "sku_id", name="uq_inventory_distributor_sku"),
        Index("ix_inventory_distributor_sku", "distributor_id", "sku_id"),
    )


# --- conversation -------------------------------------------------------------
class SessionRow(Base):
    __tablename__ = "conversation_sessions"

    session_id: Mapped[str] = mapped_column(String(48), primary_key=True)
    retailer_id: Mapped[str] = mapped_column(
        String(16), ForeignKey("retailers.retailer_id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    distributor_id: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(40), nullable=False)
    channel: Mapped[str] = mapped_column(String(16), nullable=False, default="CHAT")
    preferred_language: Mapped[str] = mapped_column(String(32), nullable=False)
    active_language: Mapped[str] = mapped_column(String(32), nullable=False)
    identity_confirmed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    current_order_id: Mapped[str | None] = mapped_column(String(48))
    outcome: Mapped[str | None] = mapped_column(String(40))
    pending_clarification: Mapped[str | None] = mapped_column(Text)
    pending_subject_sku: Mapped[str | None] = mapped_column(String(16))
    # Suggestion memory, so a refusal outlives the agent's message window.
    offered_skus: Mapped[list[str] | None] = mapped_column(JSON)
    declined_skus: Mapped[list[str] | None] = mapped_column(JSON)
    dnc_override_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = _ts()
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(),
        nullable=False,
    )
    ended_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))


class MessageRow(Base):
    __tablename__ = "conversation_messages"

    message_id: Mapped[str] = mapped_column(String(48), primary_key=True)
    # A database-assigned sequence, and the only thing transcript order depends on.
    # Ordering by created_at alone is not safe: several messages in one turn can share
    # a timestamp -- certainly under a frozen test clock, and in production whenever
    # two writes land inside the clock's resolution -- and a transcript read back in
    # the wrong order makes the agent answer the wrong utterance.
    seq: Mapped[int] = mapped_column(BigInteger, Sequence("conversation_messages_seq"),
                                     nullable=False, unique=True)
    session_id: Mapped[str] = mapped_column(
        String(48), ForeignKey("conversation_sessions.session_id", ondelete="CASCADE"),
        nullable=False,
    )
    speaker: Mapped[str] = mapped_column(String(16), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    language: Mapped[str | None] = mapped_column(String(32))
    message_metadata: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    created_at: Mapped[dt.datetime] = _ts()

    __table_args__ = (
        Index("ix_messages_session_created", "session_id", "created_at"),
        Index("ix_messages_session_seq", "session_id", "seq"),
    )


class EventRow(Base):
    """Tool-call audit trail.

    Doubles as the console's reasoning trace. Being able to show that a stock figure
    came from a check_inventory result, with a latency and a call id, is the difference
    between demonstrating a grounded agent and asserting one.
    """

    __tablename__ = "conversation_events"

    event_id: Mapped[str] = mapped_column(String(48), primary_key=True)
    # Same reason as conversation_messages.seq: the console's trace has to show tool
    # calls in the order they actually happened.
    seq: Mapped[int] = mapped_column(BigInteger, Sequence("conversation_events_seq"),
                                     nullable=False, unique=True)
    session_id: Mapped[str] = mapped_column(
        String(48), ForeignKey("conversation_sessions.session_id", ondelete="CASCADE"),
        nullable=False,
    )
    call_id: Mapped[str] = mapped_column(String(64), nullable=False)
    tool_name: Mapped[str] = mapped_column(String(64), nullable=False)
    arguments: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    success: Mapped[bool] = mapped_column(Boolean, nullable=False)
    error_code: Mapped[str | None] = mapped_column(String(64))
    result_summary: Mapped[str] = mapped_column(Text, default="")
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    iteration: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[dt.datetime] = _ts()

    __table_args__ = (
        Index("ix_events_session_created", "session_id", "created_at"),
    )


# --- orders -------------------------------------------------------------------
class OrderRow(Base):
    __tablename__ = "orders"

    order_id: Mapped[str] = mapped_column(String(48), primary_key=True)
    retailer_id: Mapped[str] = mapped_column(
        String(16), ForeignKey("retailers.retailer_id", ondelete="CASCADE"),
        nullable=False,
    )
    distributor_id: Mapped[str] = mapped_column(String(16), nullable=False)
    session_id: Mapped[str | None] = mapped_column(
        String(48), ForeignKey("conversation_sessions.session_id", ondelete="SET NULL")
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    subtotal_paise: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    snapshot_hash: Mapped[str | None] = mapped_column(String(32))
    idempotency_key: Mapped[str | None] = mapped_column(String(64), unique=True)
    created_at: Mapped[dt.datetime] = _ts()
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(),
        nullable=False,
    )
    confirmed_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    submitted_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))

    items: Mapped[list[OrderItemRow]] = relationship(
        back_populates="order", cascade="all, delete-orphan", lazy="selectin",
        order_by="OrderItemRow.id",
    )
    confirmations: Mapped[list[ConfirmationRow]] = relationship(
        back_populates="order", cascade="all, delete-orphan", lazy="selectin",
        order_by="ConfirmationRow.confirmed_at",
    )

    __table_args__ = (Index("ix_orders_retailer_created", "retailer_id", "created_at"),)


class OrderItemRow(Base):
    __tablename__ = "order_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[str] = mapped_column(
        String(48), ForeignKey("orders.order_id", ondelete="CASCADE"), nullable=False
    )
    sku_id: Mapped[str] = mapped_column(String(16), nullable=False)
    product_name: Mapped[str] = mapped_column(String(160), nullable=False)
    pack_size: Mapped[str] = mapped_column(String(32), nullable=False)
    quantity_units: Mapped[int] = mapped_column(Integer, nullable=False)
    selling_unit: Mapped[str] = mapped_column(String(32), nullable=False)
    unit_price_paise: Mapped[int] = mapped_column(Integer, nullable=False)
    line_total_paise: Mapped[int] = mapped_column(Integer, nullable=False)
    conversion_note: Mapped[str | None] = mapped_column(Text)

    order: Mapped[OrderRow] = relationship(back_populates="items")

    __table_args__ = (UniqueConstraint("order_id", "sku_id", name="uq_order_item_sku"),)


class ConfirmationRow(Base):
    """A retailer's consent, bound to one exact version of one order.

    The unique constraint on (order_id, snapshot_hash) is what makes submission
    idempotent and makes replaying an old consent impossible.
    """

    __tablename__ = "order_confirmations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    order_id: Mapped[str] = mapped_column(
        String(48), ForeignKey("orders.order_id", ondelete="CASCADE"), nullable=False
    )
    snapshot_hash: Mapped[str] = mapped_column(String(32), nullable=False)
    source_message_id: Mapped[str | None] = mapped_column(String(48))
    confirmed_text: Mapped[str | None] = mapped_column(Text)
    confirmed_at: Mapped[dt.datetime] = _ts()

    order: Mapped[OrderRow] = relationship(back_populates="confirmations")

    __table_args__ = (
        UniqueConstraint("order_id", "snapshot_hash", name="uq_confirmation_order_hash"),
    )


# --- non-order outcomes -------------------------------------------------------
class CallbackRow(Base):
    __tablename__ = "callback_tasks"

    task_id: Mapped[str] = mapped_column(String(48), primary_key=True)
    retailer_id: Mapped[str] = mapped_column(
        String(16), ForeignKey("retailers.retailer_id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    session_id: Mapped[str | None] = mapped_column(String(48))
    requested_time: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    requested_window_raw: Mapped[str | None] = mapped_column(String(64))
    note: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="PENDING")
    created_at: Mapped[dt.datetime] = _ts()


class EscalationRow(Base):
    __tablename__ = "escalations"

    escalation_id: Mapped[str] = mapped_column(String(48), primary_key=True)
    retailer_id: Mapped[str] = mapped_column(
        String(16), ForeignKey("retailers.retailer_id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    session_id: Mapped[str | None] = mapped_column(String(48))
    reason: Mapped[str] = mapped_column(String(48), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    context_snapshot: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="OPEN")
    created_at: Mapped[dt.datetime] = _ts()


class MarketInsightRow(Base):
    """A call that produced no order can still produce intelligence (CS19)."""

    __tablename__ = "market_insights"

    insight_id: Mapped[str] = mapped_column(String(48), primary_key=True)
    retailer_id: Mapped[str] = mapped_column(
        String(16), ForeignKey("retailers.retailer_id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    session_id: Mapped[str | None] = mapped_column(String(48))
    category: Mapped[str] = mapped_column(String(48), nullable=False)
    note: Mapped[str] = mapped_column(Text, nullable=False)
    mentioned_brands: Mapped[str] = mapped_column(String(240), default="")
    created_at: Mapped[dt.datetime] = _ts()


class DncAuditRow(Base):
    """Every change to a do-not-call flag, with who asked and in which session."""

    __tablename__ = "dnc_audit"

    entry_id: Mapped[str] = mapped_column(String(48), primary_key=True)
    retailer_id: Mapped[str] = mapped_column(
        String(16), ForeignKey("retailers.retailer_id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    session_id: Mapped[str | None] = mapped_column(String(48))
    previous_value: Mapped[bool] = mapped_column(Boolean, nullable=False)
    new_value: Mapped[bool] = mapped_column(Boolean, nullable=False)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[dt.datetime] = _ts()


class ImportRunRow(Base):
    """One workbook import, with its row counts and rejections."""

    __tablename__ = "import_runs"

    run_id: Mapped[str] = mapped_column(String(48), primary_key=True)
    source_path: Mapped[str] = mapped_column(Text, nullable=False)
    source_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    started_at: Mapped[dt.datetime] = _ts()
    finished_at: Mapped[dt.datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="RUNNING")
    row_counts: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    rejections: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    detected_as_of_date: Mapped[dt.date | None] = mapped_column(Date)


class RetailerSuggestionRow(Base):
    """What this retailer has been offered and refused, across every call.

    The session row already remembers suggestions within one call. This remembers them
    between calls, which is what stops the second call re-pitching what the first was
    told no about -- on a book where retailers are called every few days, that is the
    behaviour a shopkeeper notices first.

    A count rather than a log of every event: the decision it feeds needs only how many
    times they have refused and when they last did, and a row per retailer per SKU is
    bounded at 100 x 20 on this dataset where an event log is not.
    """

    __tablename__ = "retailer_suggestions"
    # The only read is "what is this retailer resting on today", so the index is on the
    # pair that query filters by rather than on either column alone.
    __table_args__ = (
        Index("ix_retailer_suggestions_declined", "retailer_id", "last_declined_on"),
    )

    retailer_id: Mapped[str] = mapped_column(
        String(16), ForeignKey("retailers.retailer_id", ondelete="CASCADE"),
        primary_key=True,
    )
    sku_id: Mapped[str] = mapped_column(
        String(16), ForeignKey("products.sku_id", ondelete="CASCADE"), primary_key=True,
    )
    offer_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    decline_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Dates, not timestamps: the cooling-off period is measured in days against the
    # dataset's own today, and storing an instant would invite comparing it to the wall
    # clock, which is the bug this system's dual clock exists to prevent.
    last_offered_on: Mapped[dt.date | None] = mapped_column(Date)
    last_declined_on: Mapped[dt.date | None] = mapped_column(Date)
    last_session_id: Mapped[str | None] = mapped_column(String(48))
    updated_at: Mapped[dt.datetime] = _ts()
