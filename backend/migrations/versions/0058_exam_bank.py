"""按车间隔离的题库、版本、审核和预检批次。"""
import sqlalchemy as sa
from alembic import op

revision = "0058"
down_revision = "0057"
branch_labels = depends_on = None


def _roles(up):
    db = op.get_bind()
    roles = sa.table("roles", sa.column("id"), sa.column("code"), sa.column("permissions", sa.JSON))
    for ident, code, raw in db.execute(sa.select(roles)).all():
        perms = dict(raw or {})
        if up:
            perms["exam.manage"] = "dept" if code == "dept_admin" else "none"
        else:
            perms.pop("exam.manage", None)
        db.execute(roles.update().where(roles.c.id == ident).values(permissions=perms))


def upgrade():
    _roles(True)
    op.create_table(
        "exam_questions",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("department_id", sa.Integer, sa.ForeignKey("departments.id"), nullable=False),
        sa.Column("code", sa.String(100), nullable=False),
        sa.Column("status", sa.String(12), nullable=False, server_default="draft"),
        sa.Column("current_version", sa.Integer, nullable=False, server_default="1"),
        sa.Column("revision", sa.Integer, nullable=False, server_default="1"),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("department_id", "code"),
        sa.CheckConstraint("status IN ('draft','approved','disabled')", name="status"),
    )
    op.create_table(
        "exam_images",
        sa.Column("digest", sa.String(64), primary_key=True),
        sa.Column("data", sa.LargeBinary, nullable=False),
    )
    op.create_table(
        "exam_question_versions",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("question_id", sa.Integer, sa.ForeignKey("exam_questions.id"), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("content", sa.JSON, nullable=False),
        sa.Column("image", sa.String(64), sa.ForeignKey("exam_images.digest")),
        sa.Column("created_by", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("question_id", "version"),
    )
    op.create_table(
        "exam_reviews",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("version_id", sa.Integer, sa.ForeignKey("exam_question_versions.id"), nullable=False),
        sa.Column("revision", sa.Integer, nullable=False),
        sa.Column("reviewed_by", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("approved_langs", sa.JSON, nullable=False),
        sa.UniqueConstraint("version_id", "revision"),
    )
    op.create_table(
        "exam_import_batches",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("department_id", sa.Integer, sa.ForeignKey("departments.id"), nullable=False),
        sa.Column("user_id", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, index=True),
        sa.Column("payload", sa.JSON),
        sa.Column("result", sa.JSON),
    )


def downgrade():
    for table in ("exam_import_batches", "exam_reviews", "exam_question_versions", "exam_images", "exam_questions"):
        op.drop_table(table)
    _roles(False)
