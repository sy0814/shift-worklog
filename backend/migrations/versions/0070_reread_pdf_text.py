"""以前用 pypdf 读 PDF，标准中文字体的字会读成乱码、批注里的字读不到：已有的 PDF 都重新读一遍（后台慢慢做）。"""
from alembic import op

revision = "0070"
down_revision = "0069"
branch_labels = depends_on = None


def upgrade():
    # 重新读完以前，原来读出的文字还能搜
    op.execute("UPDATE equipment_docs SET text_status = 'pending' WHERE content_type = 'application/pdf'")


def downgrade():
    op.execute("UPDATE equipment_docs SET text_status = CASE WHEN text_chars > 0 THEN 'ok' ELSE 'none' END "
               "WHERE text_status = 'pending'")
