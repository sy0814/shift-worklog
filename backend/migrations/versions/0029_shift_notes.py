"""Trilingual notes for each team and shift."""

import sqlalchemy as sa
from alembic import op

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "shift_notes",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("team_id", sa.Integer(), sa.ForeignKey("teams.id"), nullable=False),
        sa.Column("shift_date", sa.Date(), nullable=False),
        sa.Column("shift_kind", sa.String(10), nullable=False),
        sa.Column("content_zh", sa.Text()),
        sa.Column("content_sr", sa.Text()),
        sa.Column("content_en", sa.Text()),
        sa.Column("source_lang", sa.String(5), nullable=False),
        sa.Column("translation_status", sa.String(10), nullable=False, server_default="pending"),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("updated_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("team_id", "shift_date", "shift_kind"),
        sqlite_autoincrement=True,
    )


def downgrade() -> None:
    op.drop_table("shift_notes")
