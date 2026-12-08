"""Remember which version of a self-check finding a person marked as handled.

A finding that is still exactly the same on the next self-check stays handled;
it reopens only when the problem changes or comes back after being fixed.

Revision ID: 0035
Revises: 0034
"""
from alembic import op
import sqlalchemy as sa

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None


def upgrade():
    # No backfill: an already handled finding cannot be told apart from one the
    # self-check closed itself. If it is still present it reopens once, and
    # marking it handled again records the signature.
    op.add_column("spare_issues", sa.Column("ack_signature", sa.String(64), nullable=True))


def downgrade():
    op.drop_column("spare_issues", "ack_signature")
