"""各厂独立的班次时间、节假日、警示设置和设备编号。"""

from alembic import op
import sqlalchemy as sa

revision = "0097"
down_revision = "0096"
branch_labels = depends_on = None


def upgrade():
    db = op.get_bind()
    op.add_column("plants", sa.Column("timezone", sa.String(64)))
    for table in ("shift_config", "holidays"):
        op.add_column(table, sa.Column("plant_id", sa.Integer()))
        op.execute(f"UPDATE {table} SET plant_id=(SELECT id FROM plants WHERE code='concentrator')")
        with op.batch_alter_table(table) as b:
            b.alter_column("plant_id", existing_type=sa.Integer(), nullable=False)
            b.create_foreign_key(f"fk_{table}_plant_id_plants", "plants", ["plant_id"], ["id"], ondelete="CASCADE")
            if table == "shift_config":
                b.create_unique_constraint("uq_shift_config_plant_id", ["plant_id"])
            else:
                b.drop_constraint("pk_holidays", type_="primary")
                b.create_primary_key("pk_holidays", ["plant_id", "day"])

    # 旧库 seed 显式写 id=1，PostgreSQL 的自增序列可能还停在 1。空库留给 seed 初始化。
    if db.dialect.name == "postgresql" and db.scalar(sa.text("SELECT count(*) FROM shift_config")):
        op.execute("SELECT setval(pg_get_serial_sequence('shift_config','id'), (SELECT max(id) FROM shift_config))")
    op.execute("""INSERT INTO shift_config (plant_id, day_start, middle_start, night_start)
                  SELECT p.id, s.day_start, s.middle_start, s.night_start
                  FROM plants p CROSS JOIN shift_config s WHERE s.id=1 AND p.id<>s.plant_id""")
    op.execute("""INSERT INTO holidays (plant_id, day, kind, name)
                  SELECT p.id, h.day, h.kind, h.name
                  FROM plants p CROSS JOIN holidays h WHERE p.id<>h.plant_id""")
    op.create_table("plant_settings",
                    sa.Column("plant_id", sa.Integer(), sa.ForeignKey("plants.id", ondelete="CASCADE"), primary_key=True),
                    sa.Column("key", sa.String(50), primary_key=True),
                    sa.Column("value", sa.JSON()))
    op.execute("""INSERT INTO plant_settings (plant_id, key, value)
                  SELECT p.id, s.key, s.value FROM plants p CROSS JOIN app_settings s
                  WHERE s.key IN ('overdue_hours','overdue_handovers')""")
    with op.batch_alter_table("equipment") as b:
        b.drop_constraint("uq_equipment_code", type_="unique")
        b.create_index("ix_equipment_code", ["code"])
        b.create_unique_constraint("uq_equipment_plant_id", ["plant_id", "code"])


def downgrade():
    db = op.get_bind()
    if db.scalar(sa.text("SELECT 1 FROM equipment GROUP BY code HAVING count(*) > 1 LIMIT 1")):
        raise RuntimeError("Cannot downgrade to 0096: duplicate equipment codes across plants. "
                           "Resolve duplicate codes before downgrading.")
    with op.batch_alter_table("equipment") as b:
        b.drop_index("ix_equipment_code")
        b.drop_constraint("uq_equipment_plant_id", type_="unique")
        b.create_unique_constraint("uq_equipment_code", ["code"])
    op.execute("DELETE FROM app_settings WHERE key IN ('overdue_hours','overdue_handovers')")
    op.execute("""INSERT INTO app_settings (key, value) SELECT s.key, s.value FROM plant_settings s
                  JOIN plants p ON p.id=s.plant_id WHERE p.code='concentrator'""")
    op.drop_table("plant_settings")
    for table in ("shift_config", "holidays"):
        op.execute(f"DELETE FROM {table} WHERE plant_id<>(SELECT id FROM plants WHERE code='concentrator')")
        with op.batch_alter_table(table) as b:
            if table == "shift_config":
                b.drop_constraint("uq_shift_config_plant_id", type_="unique")
            else:
                b.drop_constraint("pk_holidays", type_="primary")
                b.create_primary_key("pk_holidays", ["day"])
            b.drop_constraint(f"fk_{table}_plant_id_plants", type_="foreignkey")
            b.drop_column("plant_id")
    op.drop_column("plants", "timezone")
