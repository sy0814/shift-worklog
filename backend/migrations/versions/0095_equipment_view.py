"""设备资料按厂查看，单台设备可以共享给全公司。"""

import sqlalchemy as sa
from alembic import op

revision = "0095"
down_revision = "0094"
branch_labels = depends_on = None


def _roles(add):
    db = op.get_bind()
    roles = sa.table("roles", sa.column("id"), sa.column("permissions", sa.JSON))
    for ident, raw in db.execute(sa.select(roles)).all():
        perms = dict(raw or {})
        if add:
            wide = any(v == "all" and (k in ("task.view", "ai.import") or k.startswith("equipment."))
                       for k, v in perms.items())
            perms["equipment.view"] = "all" if wide else "plant"
        else:
            perms.pop("equipment.view", None)
        db.execute(roles.update().where(roles.c.id == ident).values(permissions=perms))


def upgrade():
    op.add_column("equipment", sa.Column("company_shared", sa.Boolean(), nullable=False, server_default=sa.false()))
    _roles(True)


def downgrade():
    _roles(False)
    op.drop_column("equipment", "company_shared")
