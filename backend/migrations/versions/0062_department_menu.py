"""「其他电工」改成普通自定义角色；顶部菜单每个车间各一份。

Revision ID: 0062
Revises: 0061
"""
import sqlalchemy as sa
from alembic import op

revision = "0062"
down_revision = "0061"
branch_labels = depends_on = None

ROLES = sa.table("roles", sa.column("id", sa.Integer), sa.column("code", sa.String), sa.column("permissions", sa.JSON),
                 sa.column("is_builtin", sa.Boolean))
SETTINGS = sa.table("app_settings", sa.column("key", sa.String), sa.column("value", sa.JSON))
DEPTS = sa.table("departments", sa.column("id", sa.Integer), sa.column("menu", sa.JSON))
OTHER = ROLES.c.code == "other_electrician"


def _perms(up: bool) -> None:
    db = op.get_bind()
    for ident, code, raw in db.execute(sa.select(ROLES.c.id, ROLES.c.code, ROLES.c.permissions)).all():
        perms = dict(raw or {})
        if up:
            perms["menu.manage"] = "dept" if code == "dept_admin" else "none"
        else:
            perms.pop("menu.manage", None)
        db.execute(ROLES.update().where(ROLES.c.id == ident).values(permissions=perms))


def upgrade():
    db = op.get_bind()
    op.add_column("departments", sa.Column("menu", sa.JSON(), nullable=True))
    # 以前全厂一份的菜单名称（拓扑图三项）：每个车间各复制一份，以后各改各的
    names = db.scalar(sa.select(SETTINGS.c.value).where(SETTINGS.c.key == "menu_names"))
    names = {k: v for k, v in names.items() if isinstance(v, dict) and any(v.values())} if isinstance(names, dict) else {}
    if names:
        db.execute(DEPTS.update().values(menu=names))
    db.execute(SETTINGS.delete().where(SETTINGS.c.key == "menu_names"))
    _perms(True)
    # 全新安装（还没有任何账号和员工）：0034 刚建的「其他电工」不留；用着的系统保留角色、权限和人员，只去掉「内置」
    used = any(db.scalar(sa.select(sa.func.count()).select_from(sa.table(t))) for t in ("users", "workers"))
    db.execute(ROLES.update().where(OTHER).values(is_builtin=False) if used else ROLES.delete().where(OTHER))


def downgrade():
    db = op.get_bind()
    db.execute(ROLES.update().where(OTHER).values(is_builtin=True))
    _perms(False)
    menu = db.scalar(sa.select(DEPTS.c.menu).order_by(DEPTS.c.id).limit(1)) or {}
    names = {k: {l: menu[k].get(l, "") for l in ("zh", "sr", "en")}
             for k in ("topo_menu", "topology", "camera_topology") if k in menu}
    if names:
        db.execute(SETTINGS.insert().values(key="menu_names", value=names))
    op.drop_column("departments", "menu")
