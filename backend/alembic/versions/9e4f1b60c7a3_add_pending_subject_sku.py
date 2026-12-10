"""Record which product an outstanding question is about.

A retailer whose order is refused for stock answers the question, not the cart: "theek
hai, 13 kar do" means thirteen *of the line that was just refused*. With only
``pending_clarification`` (free text) stored, the sole machine-readable referent was
whatever happened to be in the draft order, so a bare quantity landed on the wrong SKU
-- silently, and after a read-back, on an order the retailer had already agreed to.

Storing the subject alongside the question makes the reference resolvable without
asking a language model to infer it.

Revision ID: 9e4f1b60c7a3
Revises: 7c2a1f4d9e01
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "9e4f1b60c7a3"
down_revision = "7c2a1f4d9e01"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "conversation_sessions",
        sa.Column("pending_subject_sku", sa.String(length=16), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("conversation_sessions", "pending_subject_sku")
