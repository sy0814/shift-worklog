"""设备资料保留原题，另存中文译名。由翻译队列分批补齐历史数据。"""
import sqlalchemy as sa
from alembic import op

revision = "0056"
down_revision = "0055"
branch_labels = depends_on = None


def upgrade():
    op.add_column("equipment_docs", sa.Column("title_zh", sa.String(500)))


def downgrade():
    op.drop_column("equipment_docs", "title_zh")
