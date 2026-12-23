"""本场答案更正、填空复核和评语。"""
import sqlalchemy as sa
from alembic import op

revision = "0060"
down_revision = "0059"
branch_labels = depends_on = None


def _roles(up):
    db = op.get_bind()
    roles = sa.table("roles", sa.column("id"), sa.column("code"), sa.column("permissions", sa.JSON))
    for ident, code, raw in db.execute(sa.select(roles)).all():
        perms = dict(raw or {})
        if up:
            perms["exam.grade"] = "dept" if code == "dept_admin" else "none"
        else:
            perms.pop("exam.grade", None)
        db.execute(roles.update().where(roles.c.id == ident).values(permissions=perms))


def upgrade():
    op.add_column("exam_items", sa.Column("override", sa.JSON(none_as_null=True)))
    op.add_column("exam_items", sa.Column("override_reason", sa.Text()))
    op.add_column("exam_items", sa.Column("override_at", sa.DateTime(timezone=True)))
    if op.get_bind().dialect.name == "sqlite":
        # 原地加可空外键，避免重建已有作答引用的表。
        op.execute("ALTER TABLE exam_items ADD COLUMN override_by INTEGER REFERENCES users(id)")
    else:
        op.add_column("exam_items", sa.Column("override_by", sa.Integer(), sa.ForeignKey("users.id")))
    op.create_table("exam_rulings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("item_id", sa.Integer(), sa.ForeignKey("exam_items.id"), nullable=False),
        sa.Column("answer_key", sa.String(64), nullable=False),
        sa.Column("value", sa.JSON(), nullable=False),
        sa.Column("correct", sa.Boolean(), nullable=False),
        sa.Column("ruled_by", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("ruled_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("item_id", "answer_key"))
    op.create_table("exam_comments",
        sa.Column("assignment_id", sa.Integer(), sa.ForeignKey("exam_assignments.id"), primary_key=True),
        sa.Column("status", sa.String(10), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_at", sa.DateTime(timezone=True)),
        sa.Column("ai", sa.JSON(none_as_null=True)),
        sa.Column("manual", sa.JSON(none_as_null=True)),
        sa.Column("basis", sa.String(64)),
        sa.Column("error", sa.String(100)),
        sa.Column("edited_by", sa.Integer(), sa.ForeignKey("users.id")),
        sa.Column("edited_at", sa.DateTime(timezone=True)),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("status IN ('queued','running','done','failed')", name="status"))
    op.create_index("ix_exam_comments_due", "exam_comments", ["status", "next_at"])
    _roles(True)


def downgrade():
    op.drop_table("exam_comments")
    op.drop_table("exam_rulings")
    for name in ("override_by", "override_at", "override_reason", "override"):
        op.drop_column("exam_items", name)
    _roles(False)
