"""Remember suggestions between calls, not just within one.

``conversation_sessions.offered_skus`` and ``declined_skus`` die with the call. A
retailer called again three days later was pitched the product they had just refused,
which is the clearest possible signal that nobody was listening. This table carries the
refusal forward, with a count so repeated refusals can decay more slowly than first
ones.

Revision ID: c47e2a9b1d35
Revises: b31d7a52c4f8
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "c47e2a9b1d35"
down_revision = "b31d7a52c4f8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "retailer_suggestions",
        sa.Column("retailer_id", sa.String(16), nullable=False),
        sa.Column("sku_id", sa.String(16), nullable=False),
        sa.Column("offer_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("decline_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_offered_on", sa.Date(), nullable=True),
        sa.Column("last_declined_on", sa.Date(), nullable=True),
        sa.Column("last_session_id", sa.String(48), nullable=True),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True),
            server_default=sa.func.now(), nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["retailer_id"], ["retailers.retailer_id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["sku_id"], ["products.sku_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("retailer_id", "sku_id"),
    )
    # The read is always "everything this retailer has refused", so the retailer side of
    # the key leads; the declined date is carried in the index because the cooling-off
    # test reads it on every row it returns.
    op.create_index(
        "ix_retailer_suggestions_declined",
        "retailer_suggestions",
        ["retailer_id", "last_declined_on"],
    )


def downgrade() -> None:
    op.drop_index("ix_retailer_suggestions_declined", table_name="retailer_suggestions")
    op.drop_table("retailer_suggestions")
