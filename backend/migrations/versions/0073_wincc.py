"""WinCC 配置与事件。历史库由接收服务按需建表。"""

import sqlalchemy as sa
from alembic import op

revision = "0073"
down_revision = "0072"
branch_labels = depends_on = None


def _roles(add):
    db = op.get_bind()
    roles = sa.table("roles", sa.column("id"), sa.column("permissions", sa.JSON))
    for ident, raw in db.execute(sa.select(roles)).all():
        perms = dict(raw or {})
        for key in ("wincc.view", "wincc.edit"):
            if add:
                perms[key] = "none"
            else:
                perms.pop(key, None)
        db.execute(roles.update().where(roles.c.id == ident).values(permissions=perms))


def upgrade():
    op.create_table(
        "wincc_events",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("source", sa.String(length=1), nullable=False),
        sa.Column("point_id", sa.Integer(), nullable=True),
        sa.Column("value", sa.Float(), nullable=True),
        sa.Column("limit", sa.Float(), nullable=True),
        sa.Column("at", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_wincc_events")),
    )
    op.create_index(op.f("ix_wincc_events_at"), "wincc_events", ["at"], unique=False)
    op.create_table(
        "wincc_point_tables",
        sa.Column("source", sa.String(length=1), nullable=False),
        sa.Column("version", sa.BigInteger(), nullable=False),
        sa.Column("mapping", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("source", "version", name=op.f("pk_wincc_point_tables")),
    )
    op.create_table(
        "wincc_points",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(length=1), nullable=False),
        sa.Column("item_id", sa.Text(), nullable=False),
        sa.Column("alias", sa.Text(), nullable=False),
        sa.Column("name_zh", sa.Text(), nullable=False),
        sa.Column("name_sr", sa.Text(), nullable=False),
        sa.Column("name_en", sa.Text(), nullable=False),
        sa.Column("unit", sa.Text(), nullable=False),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("decimals", sa.Integer(), server_default="2", nullable=False),
        sa.Column("lo", sa.Float(), nullable=True),
        sa.Column("hi", sa.Float(), nullable=True),
        sa.Column("alarm", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_wincc_points")),
        sa.UniqueConstraint("source", "item_id", name=op.f("uq_wincc_points_source")),
    )
    op.create_table(
        "wincc_reports",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("time", sa.String(length=5), nullable=False),
        sa.Column("lang", sa.String(length=2), nullable=False),
        sa.Column("point_ids", sa.JSON(), nullable=False),
        sa.Column("feishu", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("last_period", sa.BigInteger(), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_wincc_reports")),
    )
    op.create_table(
        "wincc_screens",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("name_zh", sa.Text(), nullable=False),
        sa.Column("name_sr", sa.Text(), nullable=False),
        sa.Column("name_en", sa.Text(), nullable=False),
        sa.Column("sort", sa.Integer(), server_default="0", nullable=False),
        sa.Column("data", sa.JSON(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_wincc_screens")),
    )
    op.create_table(
        "wincc_sources",
        sa.Column("code", sa.String(length=1), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("allowed_ip", sa.String(length=45), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("key_enc", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("code", name=op.f("pk_wincc_sources")),
    )
    _roles(True)


def downgrade():
    op.drop_table("wincc_sources")
    op.drop_table("wincc_screens")
    op.drop_table("wincc_reports")
    op.drop_table("wincc_points")
    op.drop_table("wincc_point_tables")
    op.drop_index(op.f("ix_wincc_events_at"), table_name="wincc_events")
    op.drop_table("wincc_events")
    _roles(False)
