"""细分角色权限，保存乐观锁版本。"""
import sqlalchemy as sa
from alembic import op

revision = "0057"
down_revision = "0056"
branch_labels = depends_on = None

OLD = {
    "spare.view": ('none', 'dept', 'all'),
    "spare.request": ('none', 'self', 'team', 'dept', 'all'),
    "spare.manage": ('none', 'dept', 'all'),
    "spare.stock": ('none', 'dept', 'all'),
    "spare.adjust": ('none', 'dept', 'all'),
    "spare.import_export": ('none', 'dept', 'all'),
    "task.view": ('team', 'dept', 'all'),
    "task.create": ('none', 'team', 'dept', 'all'),
    "task.edit": ('none', 'self', 'team', 'dept', 'all'),
    "task.status": ('none', 'self', 'team', 'dept', 'all'),
    "task.handover": ('none', 'team', 'dept', 'all'),
    "task.discard": ('none', 'team', 'dept', 'all'),
    "task.edit_done": ('none', 'team', 'dept', 'all'),
    "photo.upload": ('none', 'self', 'team', 'dept', 'all'),
    "photo.delete": ('none', 'self', 'team', 'dept', 'all'),
    "translation.correct": ('none', 'team', 'dept', 'all'),
    "attendance.edit": ('none', 'team', 'dept', 'all'),
    "overtime.edit": ('none', 'team', 'dept', 'all'),
    "schedule.team_shift": ('none', 'team', 'dept', 'all'),
    "schedule.why": ('none', 'team', 'dept', 'all'),
    "inspection.manage": ('none', 'team', 'dept', 'all'),
    "export": ('none', 'team', 'dept', 'all'),
    "worker.avatar": ('none', 'team', 'dept', 'all'),
    "worker.pin": ('none', 'team', 'dept', 'all'),
    "equipment.manage": ('none', 'dept', 'all'),
    "equipment.docs": ('none', 'dept', 'all'),
    "project.manage": ('none', 'team', 'dept', 'all'),
    "worker.manage": ('none', 'dept', 'all'),
    "team.manage": ('none', 'dept', 'all'),
    "analysis": ('none', 'dept', 'all'),
    "ai.import": ('none', 'dept', 'all'),
    "ai.ask": ('none', 'dept', 'all'),
    "topology.view": ('none', 'all'),
    "topology.edit": ('none', 'all'),
    "camera.view": ('none', 'all'),
    "camera.edit": ('none', 'all'),
}

SPLITS = {
    "project.manage": ("project.manage", "planning.manage"),
    "worker.manage": ("worker.manage", "worker.assign_role", "worker.account", "worker.schedule"),
    "equipment.manage": ("equipment.manage", "equipment.import", "equipment.retire"),
    "equipment.docs": ("equipment.docs_upload", "equipment.docs_delete"),
    "spare.stock": ("spare.receive", "spare.issue"),
    "spare.import_export": ("spare.import", "spare.export"),
}
RANK = ("none", "self", "team", "dept", "all")


def expand(raw):
    out = {k: raw[k] if raw.get(k) in scopes else scopes[0] for k, scopes in OLD.items()}
    for src, keys in SPLITS.items():
        val = out.pop(src)
        for k in keys:
            scopes = OLD.get(k, ("none", "dept", "all"))
            out[k] = raw[k] if raw.get(k) in scopes else val if val in scopes else "none"
    out["ai.import"] = min(out["ai.ask"], out["ai.import"], key=RANK.index)
    return out


def collapse(raw):
    out = dict(raw)
    for src, keys in SPLITS.items():
        out[src] = min((out.pop(k, "none") for k in keys), key=RANK.index)
    return out


def convert(up):
    db = op.get_bind()
    roles = sa.table("roles", sa.column("id"), sa.column("permissions", sa.JSON))
    for ident, raw in db.execute(sa.select(roles.c.id, roles.c.permissions)).all():
        raw = raw or {}
        perms = expand(raw) if up else collapse(raw)
        if up and raw.get("ai.import") == "all" and perms["ai.ask"] == "dept":
            db.execute(sa.text("""INSERT INTO audit_log
                (at, action, entity, entity_id, field, old_value, new_value)
                VALUES (CURRENT_TIMESTAMP, 'update', 'role', :id, 'perm:ai.import', 'all', 'dept')"""),
                {"id": str(ident)})
        db.execute(roles.update().where(roles.c.id == ident).values(permissions=perms))


def upgrade():
    op.add_column("roles", sa.Column("revision", sa.Integer, nullable=False, server_default="1"))
    convert(True)


def downgrade():
    convert(False)
    op.drop_column("roles", "revision")
