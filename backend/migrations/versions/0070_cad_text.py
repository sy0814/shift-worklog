"""CAD 等浏览器读出文字，原文和译文按资料存分段。"""
from alembic import op

revision = "0070"
down_revision = "0069"
branch_labels = depends_on = None

CAD = "content_type IN ('application/acad', 'application/dxf')"


def upgrade():
    op.execute(f"UPDATE equipment_docs SET text_status = 'unread' WHERE {CAD} AND text_status = 'none'")


def downgrade():
    op.execute(f"DELETE FROM equipment_doc_chunks WHERE doc_id IN (SELECT id FROM equipment_docs WHERE {CAD})")
    op.execute(f"UPDATE equipment_docs SET text_status = 'none', text_chars = 0 WHERE {CAD}")
