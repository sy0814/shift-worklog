"""设备资料搜索也能查 PDF 译文，已有译文由后台补读。"""
from alembic import op
import sqlalchemy as sa

revision = "0069"
down_revision = "0068"
branch_labels = depends_on = None


def upgrade():
    op.add_column("equipment_doc_chunks", sa.Column("lang", sa.String(2), nullable=True))
    op.add_column("drawing_translations", sa.Column("indexed_path", sa.String(300), nullable=True))


def downgrade():
    # 旧版本没有语言列，不能让译文混进原文和 AI 问答。
    op.execute("DELETE FROM equipment_doc_chunks WHERE lang IS NOT NULL")
    op.drop_column("drawing_translations", "indexed_path")
    op.drop_column("equipment_doc_chunks", "lang")
