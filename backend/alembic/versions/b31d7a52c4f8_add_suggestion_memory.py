"""Remember what was suggested and what was refused.

The agent sees a bounded window of recent messages, so on a long call the words in
which a retailer refused a product scroll out of view while the refusal still stands.
Holding the two lists on the session is what stops the same suggestion coming round
again twenty turns later -- the declined SKUs are filtered out of the recommendations
before the agent sees them, rather than the agent being asked to remember.

Revision ID: b31d7a52c4f8
Revises: 9e4f1b60c7a3
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "b31d7a52c4f8"
down_revision = "9e4f1b60c7a3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("conversation_sessions", sa.Column("offered_skus", sa.JSON(), nullable=True))
    op.add_column("conversation_sessions", sa.Column("declined_skus", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("conversation_sessions", "declined_skus")
    op.drop_column("conversation_sessions", "offered_skus")
