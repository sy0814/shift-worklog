"""意见反馈：问题 / 建议、截图、处理状态和回复。"""
import sqlalchemy as sa
from alembic import op

revision = "0064"
down_revision = "0063"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "feedback",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("client_id", sa.String(36), nullable=False, unique=True),
        sa.Column("kind", sa.String(10), nullable=False),
        sa.Column("status", sa.String(10), nullable=False),
        *(sa.Column(f"content_{lang}", sa.Text()) for lang in ("zh", "sr", "en")),
        sa.Column("content_lang", sa.String(5), nullable=False),
        *(sa.Column(f"reply_{lang}", sa.Text()) for lang in ("zh", "sr", "en")),
        sa.Column("reply_lang", sa.String(5)),
        sa.Column("translation_status", sa.String(10), nullable=False),
        sa.Column("translation_attempts", sa.Integer(), nullable=False),
        sa.Column("page", sa.String(300), nullable=False),
        sa.Column("device", sa.String(10), nullable=False),
        sa.Column("user_agent", sa.String(300), nullable=False),
        sa.Column("department_id", sa.Integer(), sa.ForeignKey("departments.id")),
        sa.Column("created_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("handled_by", sa.Integer(), sa.ForeignKey("users.id")),
        sa.Column("handled_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("kind IN ('problem','suggestion')", name="kind"),
        sa.CheckConstraint("status IN ('new','doing','done','declined')", name="status"),
    )
    op.create_index("ix_feedback_status", "feedback", ["status"])
    op.create_index("ix_feedback_created_by", "feedback", ["created_by"])
    op.create_table(
        "feedback_photos",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("feedback_id", sa.Integer(), sa.ForeignKey("feedback.id"), nullable=False),
        sa.Column("path", sa.String(300), nullable=False),
    )
    op.create_index("ix_feedback_photos_feedback_id", "feedback_photos", ["feedback_id"])


def downgrade():
    op.drop_table("feedback_photos")
    op.drop_table("feedback")
