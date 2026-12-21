"""设备部件安装数量，存量数据默认为一件。"""
import sqlalchemy as sa
from alembic import op

revision = "0048"
down_revision = "0047"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("equipment_parts", sa.Column("quantity", sa.Integer(), nullable=False, server_default="1"))


def downgrade():
    op.drop_column("equipment_parts", "quantity")
