"""Allow custom hours on individual attendance overrides."""

from alembic import op
import sqlalchemy as sa

revision = "0050"
down_revision = "0049"


def upgrade():
    op.add_column("attendance", sa.Column("hours", sa.String(64), nullable=True))


def downgrade():
    op.drop_column("attendance", "hours")
