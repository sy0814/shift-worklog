"""任务的每台设备一行，各自记检查结果、部件、故障类别。

0044 的 task_extra_equipment（只有附加设备）和 tasks 上的部件 / 故障类别 / 判断来源都并进 task_equipment；
tasks.equipment_id 保留，仍是第一台设备。降级时只保留第一台设备的部件和类别，附加设备回到 task_extra_equipment，检查结果丢失。
"""

import sqlalchemy as sa
from alembic import op

revision = "0045"
down_revision = "0044"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "task_equipment",
        sa.Column("task_id", sa.Integer(), sa.ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("equipment_id", sa.Integer(), sa.ForeignKey("equipment.id"), primary_key=True),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("result", sa.String(10), nullable=True),
        sa.Column("equipment_part_id", sa.Integer(), sa.ForeignKey("equipment_parts.id"), nullable=True),
        sa.Column("fault_category", sa.String(20), nullable=True),
        sa.Column("classify_source", sa.String(6), nullable=True),
    )
    op.create_index("ix_task_equipment_equipment_id", "task_equipment", ["equipment_id"])
    op.create_index("ix_task_equipment_equipment_part_id", "task_equipment", ["equipment_part_id"])
    op.execute(
        "INSERT INTO task_equipment (task_id, equipment_id, position, equipment_part_id, fault_category, classify_source) "
        "SELECT id, equipment_id, 0, equipment_part_id, fault_category, classify_source FROM tasks "
        "WHERE equipment_id IS NOT NULL"
    )
    # 附加设备以前不判断部件：任务已经判断过的，附加设备也当作判断过，升级后不会一下子补调很多次模型
    op.execute(
        "INSERT INTO task_equipment (task_id, equipment_id, position, classify_source) "
        "SELECT x.task_id, x.equipment_id, x.position, "
        "CASE WHEN t.classify_source IS NULL THEN NULL ELSE 'ai' END "
        "FROM task_extra_equipment x JOIN tasks t ON t.id = x.task_id "
        "WHERE t.equipment_id IS NULL OR t.equipment_id <> x.equipment_id"
    )
    op.drop_table("task_extra_equipment")
    op.drop_index("ix_tasks_equipment_part_id", table_name="tasks")
    with op.batch_alter_table("tasks") as batch:
        batch.drop_constraint("fk_tasks_equipment_part_id_equipment_parts", type_="foreignkey")
        batch.drop_column("equipment_part_id")
        batch.drop_column("fault_category")
        batch.drop_column("classify_source")


def downgrade():
    with op.batch_alter_table("tasks") as batch:
        batch.add_column(sa.Column("equipment_part_id", sa.Integer(), nullable=True))
        batch.add_column(sa.Column("fault_category", sa.String(20), nullable=True))
        batch.add_column(sa.Column("classify_source", sa.String(6), nullable=True))
        batch.create_foreign_key("fk_tasks_equipment_part_id_equipment_parts", "equipment_parts", ["equipment_part_id"], ["id"])
        batch.create_index("ix_tasks_equipment_part_id", ["equipment_part_id"])
    for col in ("equipment_part_id", "fault_category", "classify_source"):
        op.execute(
            f"UPDATE tasks SET {col} = (SELECT e.{col} FROM task_equipment e "
            "WHERE e.task_id = tasks.id AND e.equipment_id = tasks.equipment_id)"
        )
    op.create_table(
        "task_extra_equipment",
        sa.Column("task_id", sa.Integer(), sa.ForeignKey("tasks.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("equipment_id", sa.Integer(), sa.ForeignKey("equipment.id"), primary_key=True),
        sa.Column("position", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_index("ix_task_extra_equipment_equipment_id", "task_extra_equipment", ["equipment_id"])
    op.execute(
        "INSERT INTO task_extra_equipment (task_id, equipment_id, position) "
        "SELECT e.task_id, e.equipment_id, e.position FROM task_equipment e JOIN tasks t ON t.id = e.task_id "
        "WHERE t.equipment_id IS NULL OR t.equipment_id <> e.equipment_id"
    )
    op.drop_table("task_equipment")
