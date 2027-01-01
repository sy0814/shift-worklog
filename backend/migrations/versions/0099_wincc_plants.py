"""WinCC 按厂、厂部启用状态。历史结构 wincc 和采集端的来源字母不变。"""

import sqlalchemy as sa
from alembic import op

revision = "0099"
down_revision = "0098"
branch_labels = depends_on = None

OWNED = ("wincc_sources", "wincc_screens", "wincc_reports", "wincc_out_clients", "wincc_out_pushes")
SETTINGS = "('wincc_view','wincc_view_rev','wincc_reports_rev')"
DATA = ("departments", "equipment", "tasks", "projects", "spare_movements", "ai_reports", "ai_questions",
        "topology_ledger", "topology_versions", "camera_topology", "camera_topology_versions",
        "camera_photos", "camera_texts", "wincc_bots", "workers", "roles", "area_admins")


def _in_use():
    # 0097 给所有厂复制过班次、节假日和警示设置，不能据此启用空厂。
    used = " UNION ALL ".join(f"SELECT plant_id FROM {t} WHERE plant_id IS NOT NULL" for t in DATA)
    return f"""(code='concentrator' OR id IN ({used})
        OR id IN (SELECT plant_id FROM plant_settings WHERE key='report_schedule')
        OR code IN (SELECT s.plant FROM workshops s JOIN workers w ON w.workshop_id=s.id
                    UNION ALL SELECT s.plant FROM workshops s JOIN area_admins a ON a.workshop_id=s.id))"""


def _home(db):
    if db.dialect.name == "sqlite" and not db.connection.driver_connection.in_transaction:
        db.exec_driver_sql("BEGIN")
    pid = db.scalar(sa.text("SELECT id FROM plants WHERE code='concentrator'"))
    if pid is None:
        raise RuntimeError("0099：找不到选矿厂，无法确定旧数据的归属")
    return pid


def _nullable(db, table, nullable):
    # SQLite 重建输出表，保留已经删除的密钥或推送目标用过的最大编号。
    auto = db.dialect.name == "sqlite" and table.startswith("wincc_out_")
    if auto:
        seq = db.scalar(sa.text("SELECT seq FROM sqlite_sequence WHERE name=:t"), {"t": table})
    with op.batch_alter_table(table, table_kwargs={"sqlite_autoincrement": auto}) as b:
        b.alter_column("plant_id", existing_type=sa.Integer(), nullable=nullable)
    if auto and seq:
        db.execute(sa.text("UPDATE sqlite_sequence SET seq=:s WHERE name=:t"), {"s": seq, "t": table})


def upgrade():
    db = op.get_bind()
    home = _home(db)
    # 0098 以前这五类数据只有选矿厂使用。机器人在 0098 已经可以单独定厂。
    for table in OWNED:
        if db.scalar(sa.text(f"SELECT 1 FROM {table} WHERE plant_id<>:p LIMIT 1"), {"p": home}):
            raise RuntimeError(f"0099：{table} 的旧记录不属于选矿厂，请核对来源和归属后再升级")
    for table in OWNED:
        db.execute(sa.text(f"UPDATE {table} SET plant_id=:p WHERE plant_id IS NULL"), {"p": home})
        _nullable(db, table, False)

    op.add_column("plants", sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.execute(f"UPDATE plants SET enabled=true WHERE {_in_use()}")

    for table in ("wincc_trend_groups", "wincc_anomalies"):
        op.add_column(table, sa.Column("plant_id", sa.Integer()))
        db.execute(sa.text(f"UPDATE {table} SET plant_id=:p"), {"p": home})
        with op.batch_alter_table(table) as b:
            b.alter_column("plant_id", existing_type=sa.Integer(), nullable=False)
            b.create_foreign_key(f"fk_{table}_plant_id_plants", "plants", ["plant_id"], ["id"])
            if table == "wincc_trend_groups":
                b.drop_constraint("uq_wincc_trend_groups_user_id", type_="unique")
                b.create_unique_constraint("uq_wincc_trend_groups_user_id", ["user_id", "plant_id", "name"])
    db.execute(sa.text(f"""INSERT INTO plant_settings (plant_id, key, value)
        SELECT :p, key, value FROM app_settings WHERE key IN {SETTINGS}"""), {"p": home})
    op.execute(f"DELETE FROM app_settings WHERE key IN {SETTINGS}")


def downgrade():
    db = op.get_bind()
    home = _home(db)
    roles = sa.table("roles", sa.column("permissions", sa.JSON()))
    for perms in db.scalars(sa.select(roles.c.permissions)):
        if any(v == "plant" and (k == "overview.view" or k.startswith("wincc.")) for k, v in (perms or {}).items()):
            raise RuntimeError("0099：旧版不认识 WinCC 或运营总览的本厂权限，请先核对角色")
    for table in OWNED + ("wincc_trend_groups", "wincc_anomalies"):
        if db.scalar(sa.text(f"SELECT 1 FROM {table} WHERE plant_id<>:p LIMIT 1"), {"p": home}):
            raise RuntimeError(f"0099：{table} 已有别厂数据，退回会混用各厂的 WinCC 数据")
    if db.scalar(sa.text(f"SELECT 1 FROM plants WHERE enabled <> {_in_use()} LIMIT 1")):
        raise RuntimeError("0099：退回后再升级无法还原启用状态，可能放开准备中厂部的业务写入")
    if db.scalar(sa.text(f"SELECT 1 FROM plant_settings WHERE plant_id<>:p AND key IN {SETTINGS} LIMIT 1"), {"p": home}):
        raise RuntimeError("0099：其他厂已有 WinCC 设置，退回会混厂")

    op.execute(f"INSERT INTO app_settings (key,value) SELECT key,value FROM plant_settings WHERE key IN {SETTINGS}")
    op.execute(f"DELETE FROM plant_settings WHERE key IN {SETTINGS}")
    with op.batch_alter_table("wincc_anomalies") as b:
        b.drop_constraint("fk_wincc_anomalies_plant_id_plants", type_="foreignkey")
        b.drop_column("plant_id")
    with op.batch_alter_table("wincc_trend_groups") as b:
        b.drop_constraint("uq_wincc_trend_groups_user_id", type_="unique")
        b.create_unique_constraint("uq_wincc_trend_groups_user_id", ["user_id", "name"])
        b.drop_constraint("fk_wincc_trend_groups_plant_id_plants", type_="foreignkey")
        b.drop_column("plant_id")
    op.drop_column("plants", "enabled")
    for table in OWNED:
        _nullable(db, table, True)
