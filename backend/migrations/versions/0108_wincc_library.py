"""按厂推送曲线组和设备健康模板。旧异常卡都来自球磨机。"""

import sqlalchemy as sa
from alembic import op

revision = "0108"
down_revision = "0107"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "wincc_library",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("plant_id", sa.Integer(), sa.ForeignKey("plants.id"), nullable=False),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("code", sa.String(16)),
        sa.Column("names", sa.JSON(), nullable=False),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.Column("audience", sa.JSON(none_as_null=True)),
        sa.Column("owner_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("updated_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("rev", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("content_rev", sa.Integer(), nullable=False, server_default="1"),
        sa.UniqueConstraint("plant_id", "code"), sqlite_autoincrement=True)
    op.create_index("ix_wincc_library_plant_kind", "wincc_library", ["plant_id", "kind"])
    op.add_column("health_cases", sa.Column("template", sa.String(20), nullable=False, server_default=""))


def downgrade():
    with op.batch_alter_table("health_cases") as batch:
        batch.drop_column("template")
    op.drop_table("wincc_library")
