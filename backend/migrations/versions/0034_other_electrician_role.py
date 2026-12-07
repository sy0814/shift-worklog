"""Add a separately configurable other-electrician role without reassigning workers.

Revision ID: 0034
Revises: 0033
"""
from alembic import op
import sqlalchemy as sa

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None

# Frozen defaults for an installation whose member role is missing. Do not import
# runtime permission definitions: a later release must not change this migration.
PERMISSIONS = (
    "spare.view", "spare.request", "spare.manage", "spare.stock", "spare.adjust", "spare.import_export",
    "task.view", "task.create", "task.edit", "task.status", "task.handover", "task.discard", "task.edit_done",
    "photo.upload", "photo.delete", "translation.correct", "attendance.edit", "overtime.edit",
    "schedule.team_shift", "schedule.why", "inspection.manage", "export", "worker.avatar", "worker.pin",
    "equipment.manage", "project.manage", "worker.manage", "team.manage", "analysis",
)
MEMBER_DEFAULTS = {key: "none" for key in PERMISSIONS} | {
    "spare.view": "dept", "spare.request": "self", "task.view": "team",
    "task.status": "self", "photo.upload": "self", "photo.delete": "self",
}


def upgrade() -> None:
    connection = op.get_bind()
    roles = sa.table("roles", sa.column("id", sa.Integer), sa.column("code", sa.String),
        sa.column("name_zh", sa.String), sa.column("name_sr", sa.String), sa.column("name_en", sa.String),
        sa.column("permissions", sa.JSON), sa.column("login_mode", sa.String),
        sa.column("show_on_top", sa.Boolean), sa.column("sort_order", sa.Integer),
        sa.column("is_builtin", sa.Boolean))
    if connection.scalar(sa.select(roles.c.id).where(roles.c.code == "other_electrician")) is not None:
        return  # A same-code role may already contain deliberate local customizations.
    member = connection.execute(sa.select(roles).where(roles.c.code == "member")).mappings().first()
    permissions = dict(member["permissions"] or {}) if member else dict(MEMBER_DEFAULTS)
    mode = member["login_mode"] if member else "pin"
    top = bool(member["show_on_top"]) if member else False
    highest_order = connection.scalar(sa.select(sa.func.max(roles.c.sort_order)))
    connection.execute(roles.insert().values(
        code="other_electrician", name_zh="其他电工", name_sr="Ostali električari", name_en="Other electricians",
        permissions=permissions, login_mode=mode, show_on_top=top,
        sort_order=(highest_order if highest_order is not None else -1) + 1, is_builtin=True))


def downgrade() -> None:
    # This is seeded data, usable by older versions as a custom role. Keep it on
    # downgrade so assignments and any later local permissions are not destroyed.
    pass
