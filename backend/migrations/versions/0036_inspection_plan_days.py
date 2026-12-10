"""定期巡查项加「完成安排」：预计工期天数（空 = 普通工作）。

Revision ID: 0036
Revises: 0035
"""
import sqlalchemy as sa
from alembic import op

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 不回填：已有的巡查项保持普通工作，已经派出去的任务 / 项目不变
    op.add_column("inspection_templates", sa.Column("plan_days", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("inspection_templates", "plan_days")
