"""AI 问答提出的改动：等提问的人确认（ai_questions.proposal）。"""

from alembic import op
import sqlalchemy as sa

revision = "0053"
down_revision = "0052"


def upgrade():
    op.add_column("ai_questions", sa.Column("proposal", sa.JSON(none_as_null=True), nullable=True))


def downgrade():
    op.drop_column("ai_questions", "proposal")
