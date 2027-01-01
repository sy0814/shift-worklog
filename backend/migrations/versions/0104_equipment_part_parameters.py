"""设备部件主要技术参数。"""

import sqlalchemy as sa
from alembic import op

revision = "0104"
down_revision = "0103"
branch_labels = depends_on = None


def upgrade():
    with op.batch_alter_table("equipment_parts") as b:
        b.add_column(sa.Column("technical_parameters", sa.Text(), nullable=False, server_default=""))


def downgrade():
    with op.batch_alter_table("equipment_parts") as b:
        b.drop_column("technical_parameters")
