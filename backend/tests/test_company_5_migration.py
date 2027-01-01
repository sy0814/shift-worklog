"""0101 只扩充独立账号。停用账号的分权也不能在退回时丢失。"""

import pytest
from alembic import command
from sqlalchemy import inspect, select, text

from app import migrate
from app.models import Plant, Role, User
from .test_migrations import _seed, engine


def test_0101_roundtrip_and_guard(engine):
    cfg = migrate.alembic_config()
    with engine.begin() as db:
        cfg.attributes["connection"] = db
        command.upgrade(cfg, "0100")
        _seed(db)
        assert db.scalar(select(Plant.id).where(Plant.code == "concentrator")) != 1
        db.execute(Role.__table__.insert().values(code="demo", name_zh="示例", name_sr="Primer", name_en="Demo",
                                                permissions={"task.view": "all", "worker.manage": "plant"}))
        db.execute(text("""INSERT INTO users (id, username, full_name, role, password_hash, lang, is_active, created_at)
            VALUES (2, 'dual', '甲', 'admin', 'old-2', 'sr', true, CURRENT_TIMESTAMP),
                   (3, 'off', '乙', 'admin', 'old-3', 'zh', false, CURRENT_TIMESTAMP),
                   (4, 'staff', '丙', 'staff', 'old-4', 'en', true, CURRENT_TIMESTAMP)"""))
        roles = select(Role.code, Role.permissions, Role.revision).order_by(Role.code)
        accounts = select(User.username, User.password_hash, User.role, User.is_active, User.lang).order_by(User.id)
        before = db.execute(roles).all(), db.execute(accounts).all()
        grants = select(User.system_ops, User.company_admin).order_by(User.id)
        for i in range(2):
            command.upgrade(cfg, "head")  # 模型对应最新迁移，核对后回到 0101
            assert migrate.schema_diff(db) == []
            command.downgrade(cfg, "0101")
            assert db.execute(grants).all() == [(False, False), (True, True), (True, True), (False, False)]
            assert (db.execute(roles).all(), db.execute(accounts).all()) == before
            if i == 0:
                command.downgrade(cfg, "0100")
                assert "system_ops" not in {c["name"] for c in inspect(db).get_columns("users")}
                assert (db.execute(roles).all(), db.execute(accounts).all()) == before
                assert db.scalar(text("SELECT count(*) FROM audit_log")) == 1
        for uid, column, original in [(2, "system_ops", True), (3, "company_admin", True), (4, "system_ops", False)]:
            change = User.__table__.update().where(User.id == uid)
            db.execute(change.values({column: not original}))
            split = db.execute(grants).all()
            with pytest.raises(RuntimeError, match="恢复已收回的权限"):
                command.downgrade(cfg, "0100")
            assert migrate.current_revision(db) == "0101" and db.execute(grants).all() == split
            db.execute(change.values({column: original}))
