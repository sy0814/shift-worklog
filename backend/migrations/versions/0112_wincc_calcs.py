"""厂内计算测点。只保存定义，历史由原始秒数据即时计算。"""

import sqlalchemy as sa
from alembic import op

revision = "0112"
down_revision = "0111"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "wincc_calcs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("plant_id", sa.Integer(), sa.ForeignKey("plants.id"), nullable=False),
        sa.Column("uid", sa.String(12), nullable=False, unique=True),
        sa.Column("source", sa.String(1), nullable=False),
        sa.Column("name_zh", sa.String(80), nullable=False, server_default=""),
        sa.Column("name_sr", sa.String(80), nullable=False, server_default=""),
        sa.Column("name_en", sa.String(80), nullable=False, server_default=""),
        sa.Column("unit", sa.String(20), nullable=False, server_default=""),
        sa.Column("decimals", sa.Integer(), nullable=False, server_default="2"),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("def", sa.JSON(), nullable=False),
        sa.Column("rev", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("content_rev", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("updated_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sqlite_autoincrement=True,
    )
    op.create_index("ix_wincc_calcs_plant_id", "wincc_calcs", ["plant_id"])


def downgrade():
    op.drop_table("wincc_calcs")
