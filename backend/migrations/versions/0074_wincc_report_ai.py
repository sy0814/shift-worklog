"""WinCC 报表：末尾附 AI 总结的开关"""

import sqlalchemy as sa
from alembic import op

revision = "0074"
down_revision = "0073"
branch_labels = depends_on = None


def upgrade():
    op.add_column("wincc_reports", sa.Column("ai", sa.Boolean(), server_default=sa.false(), nullable=False))


def downgrade():
    op.drop_column("wincc_reports", "ai")
