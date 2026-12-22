"""Personal working hour templates."""

from alembic import op
import sqlalchemy as sa

revision = "0051"
down_revision = "0050"


def upgrade():
    op.add_column("users", sa.Column("hours_templates", sa.JSON(), nullable=True))


def downgrade():
    op.drop_column("users", "hours_templates")
