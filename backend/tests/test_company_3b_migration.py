"""0098 的真实旧结构、带数据往返和有损降级保护。"""
import pytest
import sqlalchemy as sa
from alembic import command
from sqlalchemy import select, text

from app import migrate
from app.models import AiQuestion, AiReport, AppSetting, CameraPhoto, CameraText, PlantSetting, Role, TopologyLedger
from .test_migrations import _seed, engine


def test_0098_round_trip(engine):
    cfg = migrate.alembic_config()
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "0097")
        _seed(conn)
        pid = conn.scalar(text("SELECT id FROM plants WHERE code='concentrator'"))
        assert pid != 1
        schedule = {"daily": {"enabled": True, "time": "08:05", "lang": "sr", "feishu": True}}
        common = {"url_enc": "demo", "topics": ["weekly"]}
        conn.execute(AppSetting.__table__.insert(), [dict(key="report_schedule", value=schedule),
                                                   dict(key="feishu_webhook", value=common)])
        conn.execute(text("""INSERT INTO wincc_bots (name,url_enc,lang,sources,kinds,topics,plant_id)
                             VALUES ('demo','demo','en','[]','[]','["daily"]',NULL)"""))
        conn.execute(text("""INSERT INTO topology_ledger (id, version, data, template, saved_at, plant_id)
                            VALUES (1,7,'{"sheets":{}}','QQ==',CURRENT_TIMESTAMP,:p)"""), dict(p=pid))
        conn.execute(text("""INSERT INTO topology_versions (version,data,summary,saved_at,plant_id)
                            SELECT version,data,'{}',saved_at,plant_id FROM topology_ledger"""))
        conn.execute(text("""INSERT INTO camera_topology (id,version,data,saved_at)
                            VALUES (1,8,'{"nodes":[{"id":"D01","photo_refs":["D01"]}]}',CURRENT_TIMESTAMP)"""))
        conn.execute(text("""INSERT INTO camera_topology_versions (version,data,summary,started_at,saved_at)
                            SELECT version,data,'{}',saved_at,saved_at FROM camera_topology"""))
        conn.execute(text("""INSERT INTO camera_photos (id,path,sha256,width,height,created_at)
                            VALUES ('D01','camera/demo.jpg','demo',40,30,CURRENT_TIMESTAMP)"""))
        conn.execute(text("""INSERT INTO camera_texts (source,source_lang,text_en,translation_status,translation_attempts,updated_at)
                            VALUES ('甲柜','zh','Test cabinet','done',2,CURRENT_TIMESTAMP)"""))
        conn.execute(text("""INSERT INTO ai_reports (department_id,created_at,kind,start,"end",lang,status,model,report_md,feishu_status)
                            VALUES (1,CURRENT_TIMESTAMP,'daily','2030-01-01','2030-01-01','sr','done','demo','Test','sent')"""))
        proposal = {"kind": "topology", "status": "pending", "ops": [], "changes": [], "day": "2030-01-01"}
        conn.execute(text("""INSERT INTO ai_questions (user_id,department_id,question,lang,proposal,created_at)
                            VALUES (1,1,'demo','zh',:prop,CURRENT_TIMESTAMP)""").bindparams(
                                sa.bindparam("prop", type_=sa.JSON())), dict(prop=proposal))
        roles = conn.execute(select(Role.code, Role.permissions).order_by(Role.id)).all()
        for run in range(2):
            command.upgrade(cfg, "head")
            assert migrate.schema_diff(conn) == []
            assert conn.execute(select(Role.code, Role.permissions).order_by(Role.id)).all() == roles
            assert conn.scalar(select(Role.plant_id).where(Role.plant_id.is_not(None))) is None
            assert conn.execute(select(TopologyLedger.plant_id, TopologyLedger.version, TopologyLedger.template)).one() == (pid, 7, "QQ==")
            for table, version in (("topology_versions", 7), ("camera_topology", 8), ("camera_topology_versions", 8)):
                assert conn.execute(text(f"SELECT plant_id,version FROM {table}")).one() == (pid, version)
            assert "D01" in str(conn.scalar(text("SELECT data FROM camera_topology_versions")))
            assert conn.execute(select(CameraPhoto.plant_id, CameraPhoto.id, CameraPhoto.path)).one() == (pid, "D01", "camera/demo.jpg")
            assert conn.execute(select(CameraText.plant_id, CameraText.text_en)).one() == (pid, "Test cabinet")
            assert conn.scalar(select(AiQuestion.proposal)) == proposal | {"plant_id": pid}
            assert conn.scalar(select(AiQuestion.topology_plant_id)) == pid
            assert conn.execute(select(AiReport.plant_id, AiReport.company, AiReport.report_md,
                                       AiReport.feishu_status)).one() == (pid, False, "Test", "sent")
            assert conn.execute(select(PlantSetting.plant_id, PlantSetting.value)
                                .where(PlantSetting.key == "report_schedule")).one() == (pid, schedule)
            assert conn.scalar(select(AppSetting.value).where(AppSetting.key == "feishu_webhook")) == common | {"plant_id": pid}
            assert conn.scalar(text("SELECT plant_id FROM wincc_bots")) == pid
            if not run:
                command.downgrade(cfg, "0097")
                assert conn.scalar(select(AppSetting.value).where(AppSetting.key == "report_schedule")) == schedule
                assert conn.scalar(select(AppSetting.value).where(AppSetting.key == "feishu_webhook")) == common
                assert sa.inspect(conn).get_pk_constraint("camera_photos")["constrained_columns"] == ["id"]
                assert sa.inspect(conn).get_pk_constraint("topology_versions")["constrained_columns"] == ["version"]
                assert conn.scalar(text("SELECT id FROM camera_topology")) == 1
                assert conn.execute(text("SELECT report_md,feishu_status FROM ai_reports")).one() == ("Test", "sent")


def test_0098_checks_old_bot_ownership(engine):
    cfg = migrate.alembic_config()
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "0097")
        conn.execute(text("""INSERT INTO wincc_bots (name,url_enc,lang,sources,kinds,plant_id)
                            SELECT 'demo','demo','en','[]','[]',id FROM plants WHERE code='mining'"""))
        with pytest.raises(RuntimeError, match="wincc_bots"):
            command.upgrade(cfg, "head")
        assert migrate.current_revision(conn) == "0097"
        assert conn.scalar(text("SELECT code FROM wincc_bots JOIN plants ON plant_id=plants.id")) == "mining"


def test_0098_refuses_unsafe_downgrade(engine):
    cfg = migrate.alembic_config()
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "head")
        command.downgrade(cfg, "0098")  # 在 0098 造数据，逐项验证这一版的退回保护。
        _seed(conn)
        other = conn.scalar(text("SELECT id FROM plants WHERE code='mining'"))
        for sql, reason in [
            ("UPDATE roles SET plant_id=:p WHERE code='leader'", "角色"),
            ("""UPDATE roles SET permissions='{"camera.view": "plant"}' WHERE code='member'""", "拓扑权限"),
            ("INSERT INTO camera_photos (plant_id,id,path,sha256,width,height,created_at) "
             "VALUES (:p,'D01','demo','demo',1,1,CURRENT_TIMESTAMP)", "camera_photos"),
            ("INSERT INTO app_settings (key,value) VALUES ('company_report_schedule','{}')", "报表计划"),
            ("""INSERT INTO plant_settings (plant_id,key,value)
                SELECT id,'report_schedule','{"daily":{"bot_ids":[]}}' FROM plants WHERE code='concentrator'""", "指定群"),
            ("""INSERT INTO ai_questions (user_id,question,lang,created_at,topology_plant_id)
                SELECT 1,'demo','zh',CURRENT_TIMESTAMP,id FROM plants WHERE code='concentrator'""", "追问"),
            ("""INSERT INTO ai_reports (company,created_at,kind,start,"end",lang,status,model)
                VALUES (true,CURRENT_TIMESTAMP,'daily','2030-01-01','2030-01-01','zh','done','demo')""", "ai_reports"),
            ("INSERT INTO wincc_bots (name,url_enc,lang,sources,kinds) VALUES ('demo','demo','en','[]','[]')", "wincc_bots"),
        ]:
            with conn.begin_nested() as tx:
                conn.execute(text(sql), dict(p=other))
                with pytest.raises(RuntimeError, match=reason):
                    command.downgrade(cfg, "0097")
                assert migrate.current_revision(conn) == "0098"
                tx.rollback()
