"""磨矿工艺分析：回路配置和化验记录。只新增两张表。"""

import sqlalchemy as sa
from alembic import op

revision = "0107"
down_revision = "0106"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "process_circuits", sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("plant_id", sa.Integer(), sa.ForeignKey("plants.id"), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("equipment_id", sa.Integer(), sa.ForeignKey("equipment.id")),
        sa.Column("config", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("rev", sa.Integer(), nullable=False, server_default="1"))
    op.create_index("ix_process_circuits_plant_id", "process_circuits", ["plant_id"])
    op.create_index("ix_process_circuits_equipment_id", "process_circuits", ["equipment_id"])
    op.create_table(
        "process_samples", sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("circuit_id", sa.Integer(), sa.ForeignKey("process_circuits.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.String(5), nullable=False),
        sa.Column("sampled_at", sa.BigInteger(), nullable=False),
        sa.Column("result_at", sa.BigInteger()),
        sa.Column("p80", sa.Float()), sa.Column("f80", sa.Float()), sa.Column("solids", sa.Float()),
        sa.Column("ore", sa.String(100), nullable=False, server_default=""),
        sa.Column("balls_kg", sa.Float()),
        sa.Column("note", sa.String(500), nullable=False, server_default=""),
        sa.Column("source", sa.String(6), nullable=False, server_default="manual"),
        sa.Column("deleted", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=False))
    op.create_index("ix_process_samples_time", "process_samples", ["circuit_id", "sampled_at"])


def downgrade():
    op.drop_table("process_samples")
    op.drop_table("process_circuits")
