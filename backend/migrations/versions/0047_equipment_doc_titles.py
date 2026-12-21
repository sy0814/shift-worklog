"""设备资料英文标题及内容摘要。旧文件按需计算，升级时不访问文件系统。"""
import sqlalchemy as sa
from alembic import op

revision = "0047"
down_revision = "0046"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("equipment_docs", sa.Column("title_en", sa.String(500)))
    op.add_column("equipment_docs", sa.Column("sha256", sa.String(64)))
    op.create_index("ix_equipment_docs_sha256", "equipment_docs", ["sha256"])


def downgrade():
    op.drop_index("ix_equipment_docs_sha256", table_name="equipment_docs")
    op.drop_column("equipment_docs", "sha256")
    op.drop_column("equipment_docs", "title_en")
