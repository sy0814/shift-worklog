"""0099 用真实旧表和虚构数据往返，含非 1 的选矿厂和会丢失的退回。"""

import pytest
import sqlalchemy as sa
from alembic import command
from sqlalchemy import select, text

from app import migrate
from app.models import (
    AppSetting, Plant, PlantSetting, Role, WinccAnomaly, WinccOutClient, WinccOutPush, WinccPoint, WinccReport, WinccScreen,
    WinccScreenCheck, WinccSource, WinccTrendGroup,
)
from .test_migrations import _seed, engine


def test_0099_roundtrip(engine):
    cfg = migrate.alembic_config()
    with engine.begin() as db:
        cfg.attributes["connection"] = db
        command.upgrade(cfg, "0098")
        _seed(db)
        pid = db.scalar(select(Plant.id).filter_by(code="concentrator"))
        assert pid != 1
        roles = db.execute(select(Role.id, Role.permissions).order_by(Role.id)).all()
        settings = dict(wincc_view={"default": {"screens": [3]}}, wincc_view_rev=2, wincc_reports_rev=4)
        db.execute(AppSetting.__table__.insert(), [dict(key=k, value=v) for k, v in settings.items()])
        db.execute(WinccSource.__table__.insert().values(code="Q", name="Demo", allowed_ip="", key_enc="sample"))
        db.execute(WinccPoint.__table__.insert().values(id=5, source="Q", item_id="Example", kind="bool"))
        db.execute(text("""INSERT INTO equipment (id, code, source_lang, translation_status, created_by, updated_by,
                    created_at, updated_at, plant_id) VALUES (6,'Demo','zh','done',1,1,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP,:p)"""),
                   dict(p=pid))
        db.execute(text("""INSERT INTO wincc_anomalies (equipment_id,kind,start,"end",verdict)
                            VALUES (6,'stop',3600,7200,'real')"""))
        data = {"items": [{"id": "p", "bind": {"run": 5}}]}
        db.execute(WinccScreen.__table__.insert().values(id=3, name_en="Demo", html="demo", data=data))
        db.execute(WinccScreenCheck.__table__.insert().values(screen_id=3, item_id="p", sig="a", result="ok",
                                                             user_id=1, at=42, note="test"))
        db.execute(WinccReport.__table__.insert().values(plant_id=pid, name="Demo", kind="shift", time="07:00",
                                                       lang="en", point_ids=[5], last_period=42))
        db.execute(WinccOutClient.__table__.insert().values(name="demo", hint="test", digest="demo", created_at=1,
                                                           all_points=True, sources=[], scopes=["latest"]))
        db.execute(WinccOutPush.__table__.insert(), [dict(name=n, url_enc="example") for n in ("A", "B")])
        db.execute(text("DELETE FROM wincc_out_pushes WHERE name='B'"))
        db.execute(text("INSERT INTO wincc_trend_groups (user_id,name,point_ids) VALUES (1,'demo','[5]')"))
        for n in range(2):
            command.upgrade(cfg, "head")
            assert migrate.schema_diff(db) == []
            assert list(db.scalars(select(Plant.id).where(Plant.enabled))) == [pid]
            assert db.execute(select(Role.id, Role.permissions).order_by(Role.id)).all() == roles
            for model in (WinccSource, WinccScreen, WinccReport, WinccOutClient, WinccOutPush, WinccTrendGroup, WinccAnomaly):
                assert db.execute(select(model.plant_id)).scalar_one() == pid
                assert not next(c for c in sa.inspect(db).get_columns(model.__tablename__) if c["name"] == "plant_id")["nullable"]
            assert db.scalar(select(WinccSource.key_enc)) == "sample"
            assert db.execute(select(WinccScreen.data, WinccScreen.html)).one() == (data, "demo")
            assert db.execute(select(WinccScreenCheck.item_id, WinccScreenCheck.note)).one() == ("p", "test")
            assert db.execute(select(WinccReport.point_ids, WinccReport.last_period)).one() == ([5], 42)
            assert db.execute(select(WinccOutClient.digest, WinccOutClient.sources)).one() == ("demo", [])
            assert db.scalar(select(WinccOutPush.url_enc)) == "example"
            assert db.scalar(select(WinccTrendGroup.point_ids)) == [5]
            assert db.execute(select(WinccAnomaly.equipment_id, WinccAnomaly.verdict, WinccAnomaly.end)).one() == (6, "real", 7200)
            assert dict(db.execute(select(PlantSetting.key, PlantSetting.value)
                                   .where(PlantSetting.plant_id == pid, PlantSetting.key.in_(settings))).all()) == settings
            if n == 0:
                command.downgrade(cfg, "0098")
                assert dict(db.execute(select(AppSetting.key, AppSetting.value)
                                       .where(AppSetting.key.in_(settings))).all()) == settings
                assert "enabled" not in {c["name"] for c in sa.inspect(db).get_columns("plants")}
                assert db.scalar(text("SELECT name FROM wincc_trend_groups")) == "demo"
                assert db.scalar(text("SELECT verdict FROM wincc_anomalies")) == "real"
        new_id = db.execute(WinccOutPush.__table__.insert().values(plant_id=pid, name="C", url_enc="demo")).inserted_primary_key[0]
        assert new_id > 2


def test_0099_previous_usage_and_bad_owner(engine):
    cfg = migrate.alembic_config()
    with engine.begin() as db:
        cfg.attributes["connection"] = db
        command.upgrade(cfg, "0098")
        _seed(db)
        ids = dict(db.execute(select(Plant.code, Plant.id)).all())
        db.execute(WinccSource.__table__.insert().values(code="Z", plant_id=ids["mining"], name="Demo", allowed_ip=""))
        with pytest.raises(RuntimeError, match="wincc_sources"):
            command.upgrade(cfg, "head")
        assert migrate.current_revision(db) == "0098"
        assert db.scalar(select(WinccSource.plant_id)) == ids["mining"]
        db.execute(text("UPDATE wincc_sources SET plant_id=:p"), dict(p=ids["concentrator"]))
        db.execute(text("UPDATE departments SET plant_id=:p, is_active=false"), dict(p=ids["mining"]))
        db.execute(text("""INSERT INTO equipment (code, source_lang, translation_status, created_by, updated_by,
                    created_at, updated_at, plant_id) VALUES ('Test','zh','done',1,1,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP,:p)"""),
                   dict(p=ids["market"]))
        command.upgrade(cfg, "head")
        assert set(db.scalars(select(Plant.code).where(Plant.enabled))) == {"mining", "concentrator", "market"}


def test_0099_refuses_unsafe_downgrade(engine):
    cfg = migrate.alembic_config()
    with engine.begin() as db:
        cfg.attributes["connection"] = db
        command.upgrade(cfg, "head")
        _seed(db)
        other = db.scalar(select(Plant.id).filter_by(code="mining"))
        for sql, reason in [
            ("UPDATE plants SET enabled=true WHERE id=:p", "启用"),
            ("UPDATE departments SET plant_id=:p", "准备中"),
            ("INSERT INTO wincc_sources (code, name, allowed_ip, plant_id) VALUES ('Z','Demo','',:p)", "wincc_sources"),
            ("INSERT INTO wincc_trend_groups (plant_id,user_id,name) VALUES (:p,1,'demo')", "wincc_trend_groups"),
            ("INSERT INTO plant_settings (plant_id,key,value) VALUES (:p,'wincc_view','{}')", "WinCC"),
            ("""UPDATE roles SET permissions='{"wincc.view": "plant"}' WHERE code='member'""", "权限"),
            ("""UPDATE roles SET permissions='{"overview.view": "plant"}' WHERE code='leader'""", "权限"),
        ]:
            with db.begin_nested() as tx:
                db.execute(text(sql), {"p": other})
                with pytest.raises(RuntimeError, match=reason):
                    command.downgrade(cfg, "0098")
                assert migrate.current_revision(db) == "0099"
                tx.rollback()
