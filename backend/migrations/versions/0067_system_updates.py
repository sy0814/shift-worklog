"""更新记录：装过的每个版本和更新内容。"""
import sqlalchemy as sa
from alembic import op

revision = "0067"
down_revision = "0066"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "system_updates",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("sha", sa.String(40), nullable=False),
        sa.Column("version_date", sa.String(40), nullable=True),
        sa.Column("from_sha", sa.String(40), nullable=True),
        sa.Column("installed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("by_name", sa.String(100), nullable=True),
        sa.Column("commits", sa.JSON(none_as_null=True), nullable=True),
    )


def downgrade():
    op.drop_table("system_updates")
