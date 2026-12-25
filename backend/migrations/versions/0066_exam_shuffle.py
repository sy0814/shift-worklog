"""出卷时分别设置选项随机、同题型内题目随机。"""
import sqlalchemy as sa
from alembic import op

revision = "0066"
down_revision = "0065"
branch_labels = depends_on = None


def upgrade():
    op.add_column("exams", sa.Column("shuffle_options", sa.Boolean(), nullable=False, server_default=sa.true()))
    op.add_column("exams", sa.Column("shuffle_questions", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("exam_assignments", sa.Column("question_order", sa.JSON(none_as_null=True), nullable=True))


def downgrade():
    with op.batch_alter_table("exam_assignments") as batch:
        batch.drop_column("question_order")
    with op.batch_alter_table("exams") as batch:
        batch.drop_column("shuffle_questions")
        batch.drop_column("shuffle_options")
