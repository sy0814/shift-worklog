"""WinCC 测点备注的人工核对标记。"""

import sqlalchemy as sa
from alembic import op

revision = "0104"
down_revision = "0103"
branch_labels = depends_on = None


def upgrade():
    op.add_column("wincc_points", sa.Column("name_checked", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade():
    with op.batch_alter_table("wincc_points") as b:
        b.drop_column("name_checked")
