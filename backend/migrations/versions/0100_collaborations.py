"""跨厂移交和借调。旧任务、出勤和人员关联的新增外键全部为空。"""

import sqlalchemy as sa
from alembic import op

revision = "0100"
down_revision = "0099"
branch_labels = depends_on = None

_LINKS = (("tasks", "collaboration_id"), ("task_workers", "loan_id"), ("attendance", "collaboration_id"))


def upgrade():
    op.create_table(
        "collaborations",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("request_key", sa.String(64), nullable=False),
        sa.Column("kind", sa.String(12), nullable=False),
        sa.Column("from_plant_id", sa.Integer, sa.ForeignKey("plants.id"), nullable=False, index=True),
        sa.Column("to_plant_id", sa.Integer, sa.ForeignKey("plants.id"), nullable=False),
        sa.Column("from_department_id", sa.Integer, sa.ForeignKey("departments.id"), nullable=False),
        sa.Column("to_department_id", sa.Integer, sa.ForeignKey("departments.id"), nullable=False),
        sa.Column("from_team_id", sa.Integer, sa.ForeignKey("teams.id"), nullable=False),
        sa.Column("to_team_id", sa.Integer, sa.ForeignKey("teams.id")),
        sa.Column("task_id", sa.Integer, sa.ForeignKey("tasks.id"), index=True),
        sa.Column("snapshot", sa.JSON, nullable=False),
        sa.Column("outcome", sa.JSON),
        sa.Column("ends_at", sa.DateTime(timezone=True)),
        sa.Column("status", sa.String(12), nullable=False, server_default="pending"),
        sa.Column("note", sa.Text, nullable=False, server_default=""),
        sa.Column("lang", sa.String(5), nullable=False),
        sa.Column("created_by", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("handled_by", sa.Integer, sa.ForeignKey("users.id")),
        sa.Column("handled_at", sa.DateTime(timezone=True)),
        sa.Column("reply", sa.Text),
        sa.UniqueConstraint("created_by", "request_key"),
        sa.CheckConstraint("from_plant_id <> to_plant_id", name="different_plants"),
        sa.CheckConstraint("kind IN ('handover', 'loan')", name="kind"),
        sa.CheckConstraint("status IN ('pending','approved','rejected','withdrawn','expired')", name="status"),
    )
    op.create_index("ix_collaborations_inbox", "collaborations", ["to_plant_id", "status"])
    op.create_table(
        "collaboration_equipment",
        sa.Column("collaboration_id", sa.Integer, sa.ForeignKey("collaborations.id"), primary_key=True),
        sa.Column("equipment_id", sa.Integer, sa.ForeignKey("equipment.id"), primary_key=True),
    )
    sqlite = op.get_bind().dialect.name == "sqlite"
    for table, column in _LINKS:
        # SQLite 也能直接增加默认 NULL 的引用列，不重建任务和出勤表。
        op.add_column(table, sa.Column(column, sa.Integer, sa.ForeignKey("collaborations.id")), inline_references=sqlite)
    op.create_index("ix_attendance_collaboration_id", "attendance", ["collaboration_id"])


def downgrade():
    db = op.get_bind()
    if db.scalar(sa.text("SELECT 1 FROM collaborations LIMIT 1")):
        raise RuntimeError("已有跨厂协作单，退回会丢失确认记录、设备授权或借调前的出勤，不能退回 0099")
    if db.scalar(sa.text("SELECT 1 FROM collaboration_equipment LIMIT 1")) or any(
            db.scalar(sa.text(f"SELECT 1 FROM {table} WHERE {column} IS NOT NULL LIMIT 1")) for table, column in _LINKS):
        raise RuntimeError("仍有跨厂协作关联，退回会丢失归属，不能退回 0099")
    settings = sa.table("app_settings", sa.column("key"), sa.column("value", sa.JSON))
    if db.scalar(sa.select(settings.c.value).where(settings.c.key == "collaboration_enabled")):
        raise RuntimeError("跨厂协作仍已开启，请先关闭总开关再退回 0099")
    op.drop_index("ix_attendance_collaboration_id", table_name="attendance")
    for table, column in _LINKS:
        op.drop_column(table, column)
    op.drop_table("collaboration_equipment")
    op.drop_table("collaborations")
