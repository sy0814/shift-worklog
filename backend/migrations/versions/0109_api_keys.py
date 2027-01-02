"""外部只读接口的个人令牌。旧角色缺少 api.use 时按 none 处理。"""

import sqlalchemy as sa
from alembic import op

revision = "0109"
down_revision = "0107"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "api_keys",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("name", sa.String(80), nullable=False),
        sa.Column("digest", sa.String(64), unique=True, nullable=False),
        sa.Column("hint", sa.String(4), nullable=False),
        sa.Column("tools", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True)),
        sa.Column("last_ip", sa.String(45)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sqlite_autoincrement=True)
    op.create_index("ix_api_keys_user_id", "api_keys", ["user_id"])


def downgrade():
    op.execute("DELETE FROM app_settings WHERE key IN ('api_access', 'api_keys_table')")
    op.drop_table("api_keys")
