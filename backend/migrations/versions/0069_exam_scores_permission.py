"""新权限「在员工名册里看考试成绩」。原来就能看成绩的角色（出卷、复核）默认给本车间，其他不给。"""
import sqlalchemy as sa
from alembic import op

revision = "0069"
down_revision = "0068"
branch_labels = depends_on = None


def _roles(change):
    db = op.get_bind()
    roles = sa.table("roles", sa.column("id"), sa.column("permissions", sa.JSON))
    for ident, raw in db.execute(sa.select(roles)).all():
        perms = dict(raw or {})
        change(perms)
        db.execute(roles.update().where(roles.c.id == ident).values(permissions=perms))


def upgrade():
    def add(perms):
        sees = any(perms.get(k) in ("dept", "all") for k in ("exam.assign", "exam.grade"))
        perms["exam.scores"] = "dept" if sees else "none"
    _roles(add)


def downgrade():
    _roles(lambda perms: perms.pop("exam.scores", None))
