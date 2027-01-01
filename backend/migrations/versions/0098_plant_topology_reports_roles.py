"""每厂一份拓扑图和定期报表、机器人收件范围、某厂共用的角色。"""
import sqlalchemy as sa
from alembic import op

revision = "0098"
down_revision = "0097"
branch_labels = depends_on = None

CURRENT = ("topology_ledger", "camera_topology")
HISTORY = ("topology_versions", "camera_topology_versions")
CAMERA = ("camera_photos", "camera_texts")
SETTINGS = sa.table("app_settings", sa.column("key"), sa.column("value", sa.JSON()))
QUESTIONS = sa.table("ai_questions", sa.column("id"), sa.column("tools", sa.JSON()),
                     sa.column("proposal", sa.JSON()), sa.column("topology_plant_id", sa.Integer()))


def _start(db):
    if db.dialect.name == "sqlite" and not db.connection.driver_connection.in_transaction:
        db.exec_driver_sql("BEGIN")
    plant = db.scalar(sa.text("SELECT id FROM plants WHERE code='concentrator'"))
    if plant is None:
        raise RuntimeError("0098：找不到选矿厂，无法确定旧数据的归属")
    return plant


def _used_network(row):
    network = {"search_network", "network_device", "network_overview", "propose_network_changes"}
    return (row.proposal or {}).get("kind") == "topology" or any(
        (t.get("name") if isinstance(t, dict) else t) in network for t in row.tools or [])


def _questions(db, plant):
    # 旧的网络工具只能查选矿厂。提问单位和查询过的台账分别记录，公司问答也可能查过台账。
    op.execute("""UPDATE ai_questions SET plant_id=(
        SELECT plant_id FROM departments WHERE departments.id=ai_questions.department_id)""")
    for row in db.execute(sa.select(QUESTIONS)):
        if not _used_network(row):
            continue
        proposal = row.proposal or {}
        values = {"topology_plant_id": plant}
        if proposal.get("kind") == "topology":
            values["proposal"] = proposal | {"plant_id": plant}
        db.execute(QUESTIONS.update().where(QUESTIONS.c.id == row.id).values(**values))


def upgrade():
    db = op.get_bind()
    plant = _start(db)
    common = SETTINGS.c.key == "feishu_webhook"
    config = db.scalar(sa.select(SETTINGS.c.value).where(common))
    if config and (config.get("plant_id", plant) != plant or config.get("plant_ids")):
        raise RuntimeError("0098：旧共用机器人的归属异常，请核对后再升级")
    for table in CURRENT + HISTORY + ("wincc_bots",):
        if db.scalar(sa.text(f"SELECT 1 FROM {table} WHERE plant_id<>:p LIMIT 1"), {"p": plant}):
            raise RuntimeError(f"0098：{table} 有不属于选矿厂的旧记录，请核对归属后再升级")
        db.execute(sa.text(f"UPDATE {table} SET plant_id=:p WHERE plant_id IS NULL"), {"p": plant})
    for table in CURRENT + HISTORY + CAMERA:
        if table in CAMERA:
            op.add_column(table, sa.Column("plant_id", sa.Integer()))
            db.execute(sa.text(f"UPDATE {table} SET plant_id=:p"), {"p": plant})
        with op.batch_alter_table(table) as b:
            b.alter_column("plant_id", existing_type=sa.Integer(), nullable=False)
            if table in CAMERA:
                b.create_foreign_key(f"fk_{table}_plant_id_plants", "plants", ["plant_id"], ["id"])
            if table in CURRENT:
                b.create_unique_constraint(f"uq_{table}_plant_id", ["plant_id"])
            elif table == "camera_texts":
                b.drop_constraint("uq_camera_texts_source", type_="unique")
                b.create_unique_constraint("uq_camera_texts_plant_id", ["plant_id", "source"])
            else:
                b.drop_constraint(f"pk_{table}", type_="primary")
                b.create_primary_key(f"pk_{table}", ["plant_id", "id" if table == "camera_photos" else "version"])
        if table in CURRENT and db.dialect.name == "postgresql":
            # 旧代码显式插入 id=1，序列可能还没用过。
            op.execute(f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), max(id)) FROM {table} HAVING count(*)>0")

    with op.batch_alter_table("roles") as b:
        b.add_column(sa.Column("plant_id", sa.Integer()))
        b.create_foreign_key("fk_roles_plant_id_plants", "plants", ["plant_id"], ["id"])
        b.create_check_constraint("scope", "department_id IS NULL OR plant_id IS NULL")
    with op.batch_alter_table("ai_questions") as b:
        for name in ("plant_id", "topology_plant_id"):
            b.add_column(sa.Column(name, sa.Integer()))
            b.create_foreign_key(f"fk_ai_questions_{name}_plants", "plants", [name], ["id"])
    _questions(db, plant)

    op.add_column("ai_reports", sa.Column("company", sa.Boolean(), nullable=False, server_default=sa.false()))
    db.execute(sa.text("UPDATE ai_reports SET plant_id=:p WHERE plant_id IS NULL"), {"p": plant})
    db.execute(sa.text("""INSERT INTO plant_settings (plant_id, key, value)
        SELECT :p, key, value FROM app_settings WHERE key='report_schedule'"""), {"p": plant})
    op.execute("DELETE FROM app_settings WHERE key='report_schedule'")
    op.add_column("wincc_bots", sa.Column("plant_ids", sa.JSON(), nullable=False, server_default="[]"))
    if config:
        db.execute(SETTINGS.update().where(common).values(value=config | {"plant_id": plant}))


def downgrade():
    db = op.get_bind()
    plant = _start(db)
    # 所有检查都在改表之前。旧程序会把所有机器人的订阅、所有单位的报表、两张图都当成一份。
    for table in CURRENT + HISTORY + CAMERA + ("wincc_bots", "ai_reports"):
        if db.scalar(sa.text(f"SELECT 1 FROM {table} WHERE plant_id<>:p OR plant_id IS NULL LIMIT 1"), {"p": plant}):
            raise RuntimeError(f"0098：{table} 有其他厂或全公司数据，退回会丢失或混厂")
    if db.scalar(sa.text("SELECT 1 FROM ai_reports WHERE company LIMIT 1")) or db.scalar(sa.text(
            "SELECT 1 FROM ai_questions WHERE plant_id<>:p OR topology_plant_id<>:p LIMIT 1"), {"p": plant}):
        raise RuntimeError("0098：有全公司报告或其他厂的问答，旧版本无法隔离")
    rows = db.execute(sa.select(QUESTIONS.c.tools, QUESTIONS.c.proposal).where(QUESTIONS.c.topology_plant_id.is_not(None)))
    if any(not _used_network(row) for row in rows):
        raise RuntimeError("0098：有沿用拓扑图权限的追问，退回会丢失可见范围")
    if db.scalar(sa.text("SELECT 1 FROM roles WHERE plant_id IS NOT NULL LIMIT 1")):
        raise RuntimeError("0098：有某厂共用的角色，退回会变成全公司共用")
    roles = sa.table("roles", sa.column("permissions", sa.JSON()))
    for perms in db.scalars(sa.select(roles.c.permissions)):
        if any(v == "plant" and k.startswith(("topology.", "camera.")) for k, v in (perms or {}).items()):
            raise RuntimeError("0098：角色有本厂拓扑权限，旧版本不认识这个范围")
    if db.scalar(sa.text("SELECT 1 FROM plant_settings WHERE key='report_schedule' AND plant_id<>:p LIMIT 1"),
                 {"p": plant}) or db.scalar(sa.text("SELECT 1 FROM app_settings WHERE key='company_report_schedule'")):
        raise RuntimeError("0098：有其他厂或全公司的报表计划，旧版本只有一份")
    schedules = sa.table("plant_settings", sa.column("key"), sa.column("value", sa.JSON()))
    schedule = db.scalar(sa.select(schedules.c.value).where(schedules.c.key == "report_schedule"))
    if any(isinstance(plan, dict) and "bot_ids" in plan for plan in (schedule or {}).values()):
        raise RuntimeError("0098：报表计划已指定群，退回会发给未选的群")
    bots = sa.table("wincc_bots", sa.column("plant_ids", sa.JSON()))
    if any(db.scalars(sa.select(bots.c.plant_ids))) or db.scalar(sa.text(
            "SELECT 1 FROM wincc_sources WHERE plant_id<>:p LIMIT 1"), {"p": plant}):
        raise RuntimeError("0098：有分厂的报警来源或订阅，退回可能发错群")
    common = SETTINGS.c.key == "feishu_webhook"
    config = db.scalar(sa.select(SETTINGS.c.value).where(common))
    # 仅有其他厂的组织结构、尚无任何分厂业务数据时，旧结构可以无损往返。
    other = db.scalar(sa.text("""SELECT 1 FROM departments WHERE plant_id<>:p UNION ALL
        SELECT 1 FROM workers w LEFT JOIN workshops s ON s.id=w.workshop_id
        WHERE w.plant_id<>:p OR s.plant<>'concentrator' LIMIT 1"""), {"p": plant})
    if other and (config or schedule or any(db.scalar(sa.text(f"SELECT 1 FROM {table} LIMIT 1"))
                                           for table in CURRENT + HISTORY + CAMERA + ("wincc_bots", "ai_reports"))):
        raise RuntimeError("0098：其他厂已有单位或直属人员，退回会共用拓扑图、机器人或报表")
    if config:
        if config.get("plant_id", plant) != plant or config.get("plant_ids"):
            raise RuntimeError("0098：共用机器人已分厂或收公司消息，退回会发错群")
        db.execute(SETTINGS.update().where(common).values(
            value={k: v for k, v in config.items() if k not in ("plant_id", "plant_ids")}))

    op.execute("""INSERT INTO app_settings (key, value)
                  SELECT key, value FROM plant_settings WHERE key='report_schedule'""")
    op.execute("DELETE FROM plant_settings WHERE key='report_schedule'")
    op.drop_column("wincc_bots", "plant_ids")
    op.drop_column("ai_reports", "company")
    with op.batch_alter_table("ai_questions") as b:
        for name in ("plant_id", "topology_plant_id"):
            b.drop_constraint(f"fk_ai_questions_{name}_plants", type_="foreignkey")
            b.drop_column(name)
    with op.batch_alter_table("roles") as b:
        b.drop_constraint("scope", type_="check")
        b.drop_constraint("fk_roles_plant_id_plants", type_="foreignkey")
        b.drop_column("plant_id")
    for table in CURRENT + HISTORY + CAMERA:
        if table in CURRENT:
            op.execute(f"UPDATE {table} SET id=1")
        with op.batch_alter_table(table) as b:
            if table in CURRENT:
                b.drop_constraint(f"uq_{table}_plant_id", type_="unique")
            elif table == "camera_texts":
                b.drop_constraint("uq_camera_texts_plant_id", type_="unique")
                b.create_unique_constraint("uq_camera_texts_source", ["source"])
            else:
                b.drop_constraint(f"pk_{table}", type_="primary")
                b.create_primary_key(f"pk_{table}", ["id" if table == "camera_photos" else "version"])
            if table in CAMERA:
                b.drop_constraint(f"fk_{table}_plant_id_plants", type_="foreignkey")
                b.drop_column("plant_id")
            else:
                b.alter_column("plant_id", existing_type=sa.Integer(), nullable=True)
