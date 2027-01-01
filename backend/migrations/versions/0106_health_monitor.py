"""设备健康监测试点：配置、基线版本、异常卡。只新增三张表。"""

import sqlalchemy as sa
from alembic import op

revision = "0106"
down_revision = "0105"
branch_labels = depends_on = None


def _device():
    return sa.Column("equipment_id", sa.Integer(), sa.ForeignKey("equipment.id", ondelete="CASCADE"), nullable=False)


def upgrade():
    op.create_table(
        "health_setups", _device(),
        sa.Column("plant_id", sa.Integer(), sa.ForeignKey("plants.id"), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("paused", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("config", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("rev", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("mark", sa.BigInteger()),
        sa.PrimaryKeyConstraint("equipment_id"))
    op.create_table(
        "health_baselines", sa.Column("id", sa.Integer(), primary_key=True), _device(),
        sa.Column("until", sa.BigInteger(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.BigInteger(), nullable=False),
        sa.UniqueConstraint("equipment_id", "until"))
    op.create_table(
        "health_cases", sa.Column("id", sa.Integer(), primary_key=True), _device(),
        sa.Column("plant_id", sa.Integer(), sa.ForeignKey("plants.id"), nullable=False),
        sa.Column("rule", sa.String(20), nullable=False),
        sa.Column("grp", sa.String(10), nullable=False),
        sa.Column("level", sa.Integer(), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column("start", sa.BigInteger(), nullable=False),
        sa.Column("end", sa.BigInteger(), nullable=False),
        sa.Column("last_seen", sa.BigInteger(), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("rule_version", sa.Integer(), nullable=False),
        sa.Column("verdict", sa.String(7), nullable=False, server_default=""),
        sa.Column("cause", sa.Text(), nullable=False, server_default=""),
        sa.Column("action", sa.Text(), nullable=False, server_default=""),
        sa.Column("effect", sa.Text(), nullable=False, server_default=""),
        sa.Column("task_id", sa.Integer(), sa.ForeignKey("tasks.id")),
        sa.Column("reviewed_by", sa.Integer(), sa.ForeignKey("users.id")),
        sa.Column("reviewed_at", sa.BigInteger()))
    op.create_index("ix_health_cases_device", "health_cases", ["equipment_id", "rule", "start"])
    op.create_index("ix_health_cases_task_id", "health_cases", ["task_id"])


def downgrade():
    for name in ("health_cases", "health_baselines", "health_setups"):
        op.drop_table(name)
