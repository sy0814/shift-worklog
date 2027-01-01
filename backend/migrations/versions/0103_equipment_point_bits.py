"""设备关联的状态字运行位、故障位。"""

import sqlalchemy as sa
from alembic import op

revision = "0103"
down_revision = "0102"
branch_labels = depends_on = None

CHECKS = {
    "run_bit": "run_bit BETWEEN 0 AND 31",
    "fault_bit": "fault_bit BETWEEN 0 AND 31",
    "distinct_bits": "run_bit <> fault_bit",
    "bit_role": "role = 'other' OR (run_bit IS NULL AND fault_bit IS NULL)",
}


def upgrade():
    with op.batch_alter_table("equipment_points") as b:
        b.add_column(sa.Column("run_bit", sa.Integer(), nullable=True))
        b.add_column(sa.Column("fault_bit", sa.Integer(), nullable=True))
        for name, condition in CHECKS.items():
            b.create_check_constraint(name, condition)


def downgrade():
    with op.batch_alter_table("equipment_points") as b:
        for name in CHECKS:
            b.drop_constraint(op.f(f"ck_equipment_points_{name}"), type_="check")
        b.drop_column("fault_bit")
        b.drop_column("run_bit")
