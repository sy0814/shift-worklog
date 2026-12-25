"""考试在「考试管理」列表里隐藏 / 恢复。"""
import sqlalchemy as sa
from alembic import op

revision = "0068"
down_revision = "0067"
branch_labels = depends_on = None


def upgrade():
    op.add_column("exams", sa.Column("hidden_at", sa.DateTime(timezone=True), nullable=True))


def downgrade():
    with op.batch_alter_table("exams") as batch:
        batch.drop_column("hidden_at")
