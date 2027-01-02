"""WinCC 变量管理中的连接、组和地址。"""

import sqlalchemy as sa
from alembic import op

revision = "0111"
down_revision = "0110"
branch_labels = depends_on = None

FIELDS = ("plc_conn", "plc_group", "plc_address")


def upgrade():
    for field in FIELDS:
        op.add_column("wincc_points", sa.Column(field, sa.Text(), nullable=False, server_default=""))


def downgrade():
    with op.batch_alter_table("wincc_points") as batch:
        for field in FIELDS:
            batch.drop_column(field)
