"""考完给不给考生看正确答案和解析，出卷的人选。"""
import sqlalchemy as sa
from alembic import op

revision = "0063"
down_revision = "0062"
branch_labels = depends_on = None


def upgrade():
    op.add_column("exams", sa.Column("show_answers", sa.Boolean(), nullable=False, server_default=sa.true()))


def downgrade():
    with op.batch_alter_table("exams") as batch:
        batch.drop_column("show_answers")
