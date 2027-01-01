"""独立管理员账号分开授予系统运维、公司业务管理。"""

import sqlalchemy as sa
from alembic import op

revision = "0101"
down_revision = "0100"
branch_labels = None
depends_on = None


def upgrade():
    for key in ("system_ops", "company_admin"):
        op.add_column("users", sa.Column(key, sa.Boolean(), nullable=False, server_default=sa.false()))
    op.execute("UPDATE users SET system_ops = true, company_admin = true WHERE role = 'admin'")


def downgrade():
    # 包括停用账号。旧程序重新启用时会按 role 给回全部权限。
    if op.get_bind().scalar(sa.text("""
        SELECT 1 FROM users WHERE (role = 'admin' AND NOT (system_ops AND company_admin))
        OR (role <> 'admin' AND (system_ops OR company_admin)) LIMIT 1
    """)):
        raise RuntimeError("不能退回 0100：旧程序会丢失分开的管理员授权，或恢复已收回的权限。请先核对所有账号（含停用）。")
    with op.batch_alter_table("users") as batch:
        batch.drop_column("company_admin")
        batch.drop_column("system_ops")
