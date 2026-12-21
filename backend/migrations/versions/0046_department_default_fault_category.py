"""车间的默认故障类别：填设备检查结果时预先选上（例如电气车间 = 电气），人能改；空 = 不预选。"""

import sqlalchemy as sa
from alembic import op

revision = "0046"
down_revision = "0045"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("departments") as batch:
        batch.add_column(sa.Column("default_fault_category", sa.String(20), nullable=True))


def downgrade():
    with op.batch_alter_table("departments") as batch:
        batch.drop_column("default_fault_category")
