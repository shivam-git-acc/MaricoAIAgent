"""Add a monotonic sequence to conversation messages and tool events.

Transcript order was derived from ``created_at``, which is not safe: several messages
written in one turn can carry the same timestamp, and the tie then fell to a random
UUID. The agent would answer whichever earlier utterance happened to sort last, and the
console's reasoning trace would show tool calls out of order.

A database-assigned sequence removes the ambiguity. Existing rows are backfilled in
timestamp order so history that is already stored keeps the order it was written in.

Revision ID: 7c2a1f4d9e01
Revises: 3b8c9eb842b7
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "7c2a1f4d9e01"
down_revision = "3b8c9eb842b7"
branch_labels = None
depends_on = None

_TABLES = (
    ("conversation_messages", "conversation_messages_seq", "message_id"),
    ("conversation_events", "conversation_events_seq", "event_id"),
)


def upgrade() -> None:
    for table, sequence, pk in _TABLES:
        op.execute(sa.text(f"CREATE SEQUENCE IF NOT EXISTS {sequence}"))
        # Nullable first, so the backfill can run before the constraint applies.
        op.add_column(table, sa.Column("seq", sa.BigInteger(), nullable=True))
        op.execute(sa.text(
            f"""
            UPDATE {table} AS target
               SET seq = ordered.row_number
              FROM (
                    SELECT {pk},
                           row_number() OVER (ORDER BY created_at, {pk}) AS row_number
                      FROM {table}
                   ) AS ordered
             WHERE target.{pk} = ordered.{pk}
            """
        ))
        # Move the sequence past whatever was backfilled, so new rows do not collide.
        op.execute(sa.text(
            f"SELECT setval('{sequence}', GREATEST(COALESCE((SELECT MAX(seq) FROM {table}), 0), 1))"
        ))
        op.alter_column(table, "seq", nullable=False)
        op.execute(sa.text(
            f"ALTER TABLE {table} ALTER COLUMN seq SET DEFAULT nextval('{sequence}')"
        ))
        op.execute(sa.text(f"ALTER SEQUENCE {sequence} OWNED BY {table}.seq"))
        op.create_unique_constraint(f"uq_{table}_seq", table, ["seq"])

    op.create_index(
        "ix_messages_session_seq", "conversation_messages", ["session_id", "seq"]
    )


def downgrade() -> None:
    op.drop_index("ix_messages_session_seq", table_name="conversation_messages")
    for table, sequence, _pk in _TABLES:
        op.drop_constraint(f"uq_{table}_seq", table, type_="unique")
        op.drop_column(table, "seq")
        op.execute(sa.text(f"DROP SEQUENCE IF EXISTS {sequence}"))
