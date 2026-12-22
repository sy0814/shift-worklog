"""资料导入预览及塞语标题。"""
import sqlalchemy as sa
from alembic import op

revision = "0049"
down_revision = "0048"
branch_labels = depends_on = None


def _permission(enable):
    roles = sa.table("roles", sa.column("id", sa.Integer()), sa.column("permissions", sa.JSON()))
    conn = op.get_bind()
    for rid, values in conn.execute(sa.select(roles.c.id, roles.c.permissions)).all():
        updated = dict(values or {})
        if enable:
            updated.setdefault("ai.import", "none")
        else:
            updated.pop("ai.import", None)
        if updated != values:
            conn.execute(roles.update().where(roles.c.id == rid).values(permissions=updated))


def upgrade():
    _permission(True)
    op.add_column("equipment_docs", sa.Column("title_sr", sa.String(500)))
    op.create_table("document_reviews",
                    sa.Column("token", sa.String(32), primary_key=True),
                    sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
                    sa.Column("dept_id", sa.Integer()),
                    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
                    sa.Column("data", sa.JSON(), nullable=False))
    for column in ("owner_id", "created_at"):
        op.create_index("ix_document_reviews_" + column, "document_reviews", [column])


def downgrade():
    _permission(False)
    op.drop_table("document_reviews")
    op.drop_column("equipment_docs", "title_sr")
