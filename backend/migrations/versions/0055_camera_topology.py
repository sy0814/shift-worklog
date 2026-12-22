"""监控视频拓扑图：当前数据、历史版本、照片、译文；角色权限加「监控视频拓扑图：查看 / 修改」。"""
import sqlalchemy as sa
from alembic import op

revision = "0055"
down_revision = "0053"  # 编号跳过 0054：有一台测试机的 0054 已经用在别的改动上
branch_labels = depends_on = None

NEW = {"camera.view": "all", "camera.edit": "none"}  # 和网络拓扑图一样：所有人能看；修改由管理员在「角色权限」里分配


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
    op.create_table("camera_topology",
                    sa.Column("id", sa.Integer(), primary_key=True),
                    sa.Column("version", sa.Integer(), nullable=False),
                    sa.Column("data", sa.JSON(), nullable=False),
                    sa.Column("saved_at", sa.DateTime(timezone=True), nullable=False),
                    sa.Column("saved_by", sa.Integer(), sa.ForeignKey("users.id")))
    op.create_table("camera_topology_versions",
                    sa.Column("version", sa.Integer(), primary_key=True, autoincrement=False),
                    sa.Column("data", sa.JSON(), nullable=False),
                    sa.Column("summary", sa.JSON(), nullable=False),
                    sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
                    sa.Column("saved_at", sa.DateTime(timezone=True), nullable=False),
                    sa.Column("saved_by", sa.Integer(), sa.ForeignKey("users.id")))
    op.create_table("camera_photos",
                    sa.Column("id", sa.String(40), primary_key=True),
                    sa.Column("path", sa.String(300), nullable=False),
                    sa.Column("sha256", sa.String(64), nullable=False),
                    sa.Column("width", sa.Integer(), nullable=False),
                    sa.Column("height", sa.Integer(), nullable=False),
                    sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
                    sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id")))
    op.create_table("camera_texts",
                    sa.Column("id", sa.Integer(), primary_key=True),
                    sa.Column("source", sa.String(500), nullable=False, unique=True),
                    sa.Column("source_lang", sa.String(5), nullable=False),
                    sa.Column("text_zh", sa.Text()),
                    sa.Column("text_sr", sa.Text()),
                    sa.Column("text_en", sa.Text()),
                    sa.Column("translation_status", sa.String(20), nullable=False),
                    sa.Column("translation_attempts", sa.Integer(), nullable=False),
                    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False))


def downgrade():
    _permission(False)
    for name in ("camera_texts", "camera_photos", "camera_topology_versions", "camera_topology"):
        op.drop_table(name)
