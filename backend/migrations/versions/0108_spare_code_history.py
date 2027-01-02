"""Track previous workshop spare codes independently of merges and stock."""

import sqlalchemy as sa
from alembic import op

revision = "0108"
down_revision = "0107"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "spare_code_history",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("spare_id", sa.Integer(), sa.ForeignKey("spare_parts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("department_id", sa.Integer(), sa.ForeignKey("departments.id"), nullable=False),
        sa.Column("old_code", sa.String(80), nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("batch_id", sa.String(36), nullable=False),
    )
    op.create_index("ix_spare_code_history_spare_id", "spare_code_history", ["spare_id"])
    op.create_index("ix_spare_code_history_department_code", "spare_code_history", ["department_id", "old_code"])


def downgrade() -> None:
    op.drop_table("spare_code_history")
