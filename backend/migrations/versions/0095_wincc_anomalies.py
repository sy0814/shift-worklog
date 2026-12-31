"""WinCC 异常预警（试运行）：新表，不改现有数据。"""

import sqlalchemy as sa
from alembic import op

revision = "0095"
down_revision = "0094"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "wincc_anomalies",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("equipment_id", sa.Integer(), nullable=False),
        sa.Column("point_id", sa.Integer(), nullable=True),
        sa.Column("kind", sa.String(5), nullable=False),
        sa.Column("start", sa.BigInteger(), nullable=False),
        sa.Column("end", sa.BigInteger(), nullable=False),
        sa.Column("value", sa.Float(), nullable=True),
        sa.Column("lo", sa.Float(), nullable=True),
        sa.Column("hi", sa.Float(), nullable=True),
        sa.Column("verdict", sa.String(5), server_default="", nullable=False),
        sa.ForeignKeyConstraint(["equipment_id"], ["equipment.id"],
                                name="fk_wincc_anomalies_equipment_id_equipment", ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id", name="pk_wincc_anomalies"),
    )
    op.create_index("ix_wincc_anomalies_device", "wincc_anomalies", ["equipment_id", "start"])
    op.create_index("ix_wincc_anomalies_start", "wincc_anomalies", ["start"])


def downgrade():
    op.drop_table("wincc_anomalies")
