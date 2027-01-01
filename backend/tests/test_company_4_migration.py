"""0100 只给旧行加空引用。保留已有协作记录时必须拒绝退回。"""

import pytest
import sqlalchemy as sa
from alembic import command
from sqlalchemy import select, text

from app import migrate
from app.models import AppSetting, Attendance, Collaboration, Plant, Role, Task, TaskWorker
from .test_migrations import _seed, engine


def test_0100_roundtrip_and_guard(engine):
    cfg = migrate.alembic_config()
    with engine.begin() as db:
        cfg.attributes["connection"] = db
        command.upgrade(cfg, "0099")
        _seed(db)
        home = db.scalar(select(Plant.id).where(Plant.code == "concentrator"))
        assert home != 1
        roles = db.execute(select(Role.id, Role.permissions).order_by(Role.id)).all()
        db.execute(text("""INSERT INTO attendance (worker_id, day, status, shift_kind, team_id, note,
            source, updated_by, updated_at) VALUES (1, '2026-12-24','present','day',1,'假设','manual',1,CURRENT_TIMESTAMP)"""))
        db.execute(text("UPDATE tasks SET plant_id=:p"), {"p": home})
        for step in range(2):
            command.upgrade(cfg, "head")
            assert migrate.schema_diff(db) == []
            command.downgrade(cfg, "0100")
            assert db.scalar(select(AppSetting.value).where(AppSetting.key == "collaboration_enabled")) is None
            assert db.execute(select(Role.id, Role.permissions).order_by(Role.id)).all() == roles
            assert db.execute(select(Task.plant_id, Task.content_zh, Task.collaboration_id)).one() == (home, "检查球磨机", None)
            assert db.execute(select(TaskWorker.worker_id, TaskWorker.loan_id)).one() == (1, None)
            assert db.execute(select(Attendance.note, Attendance.collaboration_id)).one() == ("假设", None)
            if step == 0:
                command.downgrade(cfg, "0099")
                assert "collaborations" not in sa.inspect(db).get_table_names()
                assert db.scalar(text("SELECT count(*) FROM task_workers")) == 1
                assert db.scalar(text("SELECT note FROM attendance")) == "假设"
                assert db.scalar(text("SELECT count(*) FROM audit_log")) == 1
        db.execute(AppSetting.__table__.insert().values(key="collaboration_enabled", value=True))
        with pytest.raises(RuntimeError, match="总开关"):
            command.downgrade(cfg, "0099")
        db.execute(sa.update(AppSetting).where(AppSetting.key == "collaboration_enabled").values(value=False))
        away = db.scalar(select(Plant.id).where(Plant.code == "mining"))
        db.execute(Collaboration.__table__.insert().values(
            request_key="demo", kind="loan", status="rejected", from_plant_id=home, to_plant_id=away,
            from_department_id=1, to_department_id=1, from_team_id=1, snapshot={"count": 1}, lang="zh", created_by=1))
        with pytest.raises(RuntimeError, match="丢失确认记录"):
            command.downgrade(cfg, "0099")
        assert migrate.current_revision(db) == "0100"
        assert db.scalar(select(Collaboration.snapshot)) == {"count": 1}
