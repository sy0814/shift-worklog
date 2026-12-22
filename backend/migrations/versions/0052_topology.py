"""网络拓扑台账：当前数据 + 历史版本；角色权限加「网络拓扑：查看 / 修改」。"""
import sqlalchemy as sa
from alembic import op

revision = "0052"
down_revision = "0051"
branch_labels = depends_on = None

NEW = {"topology.view": "all", "topology.edit": "none"}  # 所有人能看；修改由管理员在「角色权限」里分配


def _permission(enable):
    roles = sa.table("roles", sa.column("id", sa.Integer()), sa.column("permissions", sa.JSON()))
    conn = op.get_bind()
    for rid, values in conn.execute(sa.select(roles.c.id, roles.c.permissions)).all():
        updated = {k: v for k, v in (values or {}).items() if enable or k not in NEW}
        if enable:
            updated = NEW | updated
        if updated != values:
            conn.execute(roles.update().where(roles.c.id == rid).values(permissions=updated))


def upgrade():
    _permission(True)
    op.create_table("topology_ledger",
                    sa.Column("id", sa.Integer(), primary_key=True),
                    sa.Column("version", sa.Integer(), nullable=False),
                    sa.Column("data", sa.JSON(), nullable=False),
                    sa.Column("template", sa.Text()),
                    sa.Column("saved_at", sa.DateTime(timezone=True), nullable=False),
                    sa.Column("saved_by", sa.Integer(), sa.ForeignKey("users.id")))
    op.create_table("topology_versions",
                    sa.Column("version", sa.Integer(), primary_key=True, autoincrement=False),
                    sa.Column("data", sa.JSON(), nullable=False),
                    sa.Column("summary", sa.JSON(), nullable=False),
                    sa.Column("saved_at", sa.DateTime(timezone=True), nullable=False),
                    sa.Column("saved_by", sa.Integer(), sa.ForeignKey("users.id")))


def downgrade():
    _permission(False)
    op.drop_table("topology_versions")
    op.drop_table("topology_ledger")
