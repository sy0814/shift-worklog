"""图纸翻译：每份资料的译文、图纸文字的译文（全厂共用）。"""
import sqlalchemy as sa
from alembic import op

revision = "0064"
down_revision = "0063"
branch_labels = depends_on = None


def upgrade():
    op.create_table(
        "drawing_translations",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("doc_id", sa.Integer(), nullable=False),
        sa.Column("lang", sa.String(2), nullable=False),
        sa.Column("status", sa.String(8), nullable=False, server_default="pending"),
        sa.Column("reason", sa.String(20), nullable=True),
        sa.Column("path", sa.String(300), nullable=True),
        sa.Column("anyway", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("redo", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("info", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("not_before", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["doc_id"], ["equipment_docs.id"], name=op.f("fk_drawing_translations_doc_id_equipment_docs")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_drawing_translations")),
        sa.UniqueConstraint("doc_id", "lang", name=op.f("uq_drawing_translations_doc_id")),
    )
    op.create_index(op.f("ix_drawing_translations_doc_id"), "drawing_translations", ["doc_id"])
    op.create_index(op.f("ix_drawing_translations_status"), "drawing_translations", ["status"])
    op.create_table(
        "drawing_texts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("lang", sa.String(2), nullable=False),
        sa.Column("key", sa.String(64), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("near", sa.Text(), nullable=False, server_default=""),
        sa.Column("status", sa.String(8), nullable=False, server_default="pending"),
        sa.Column("full", sa.Text(), nullable=False, server_default=""),
        sa.Column("short", sa.Text(), nullable=False, server_default=""),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_drawing_texts")),
        sa.UniqueConstraint("lang", "key", name=op.f("uq_drawing_texts_lang")),
    )
    op.create_index(op.f("ix_drawing_texts_status"), "drawing_texts", ["status"])


def downgrade():
    op.drop_table("drawing_texts")
    op.drop_table("drawing_translations")
