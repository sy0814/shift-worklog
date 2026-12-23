"""填空复核的 AI 建议。"""
import sqlalchemy as sa
from alembic import op

revision = "0061"
down_revision = "0060"
branch_labels = depends_on = None


def upgrade():
    op.create_table("exam_suggestions",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("item_id", sa.Integer(), sa.ForeignKey("exam_items.id"), nullable=False),
        sa.Column("answer_key", sa.String(64), nullable=False),
        sa.Column("verdict", sa.String(6), nullable=False),
        sa.Column("reason", sa.JSON(), nullable=False),
        sa.Column("basis", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("item_id", "answer_key"),
        sa.CheckConstraint("verdict IN ('right','wrong','unsure')", name="verdict"))


def downgrade():
    op.drop_table("exam_suggestions")
