"""WinCC 断线事件的原因和说明。"""

from alembic import op
import sqlalchemy as sa

revision = "0102"
down_revision = "0101"
branch_labels = depends_on = None


def upgrade():
    with op.batch_alter_table("wincc_events") as b:
        b.add_column(sa.Column("cause", sa.String(12), nullable=True))
        b.add_column(sa.Column("detail", sa.String(120), nullable=True))


def downgrade():
    with op.batch_alter_table("wincc_events") as b:
        b.drop_column("detail")
        b.drop_column("cause")
