from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.db import SessionLocal, get_db
from app.main import app
from app.models import Equipment, InspectionTemplate, Project, Task, Team, User, utcnow


@pytest.fixture
def history(admin_h):
    with SessionLocal() as db:
        department_id = db.scalar(select(Team.department_id).where(Team.code == "T1"))
        admin_id = db.scalar(select(User.id).where(User.username == "admin"))
        owner = {"created_by": admin_id, "updated_by": admin_id}
        now = utcnow()
        team = Team(code="SUGGESTIONS", kind="manual", department_id=department_id,
                    name_zh="常用", name_sr="Predlozi", name_en="Suggestions")
        equipment = Equipment(code="SUG-01", name_zh="泵", name_sr="Pumpa", name_en="Pump",
                              source_lang="en", **owner)
        inspection = InspectionTemplate(name="Test inspection", content="Test", lang="en", kind="daily",
                                        start_date=now.date(), department_id=department_id, **owner)
        db.add_all([team, equipment, inspection])
        db.flush()
        project = Project(name_en="Test project", source_lang="en", team_id=team.id, **owner)
        db.add(project)
        db.flush()

        def add(text, minutes_ago, **fields):
            recorded = now - timedelta(minutes=minutes_ago)
            data = dict(content_en=text, status="not_started", kind="other")
            task = Task(client_id=str(uuid4()), source_lang="en", team_id=team.id, origin_team_id=team.id,
                        recorded_at=recorded, chain_started_at=recorded, shift_date=recorded.date(),
                        shift_kind="day", **owner, **(data | fields))
            db.add(task)
            return task

        app.dependency_overrides[get_db] = lambda: db
        try:
            yield db, team.id, equipment, inspection.id, project.id, now, add
        finally:
            app.dependency_overrides.pop(get_db)


def test_rank_and_filter_suggestions(client, admin_h, history):
    db, team_id, equipment, inspection_id, project_id, now, add = history
    original = add("Check belt", 30, status="handed_over")
    add(" Check\t belt\n", 20)
    latest = add("Check belt", 10, content_zh="检查皮带", content_sr="Proveri traku",
                 equipment_id=equipment.id, kind="maintenance")
    add("Grease pump", 60)
    add("Grease pump", 50, visible_from=now - timedelta(minutes=1))
    add("check belt", 5)
    db.flush()
    add("Check belt", 1, source_task_id=original.id)
    add("Check belt", 1, inspection_id=inspection_id)
    add("Check belt", 1, project_id=project_id)
    add("Check belt", 1, status="discarded")
    add("Check belt", 1, visible_from=now + timedelta(days=1))
    add("Check belt", 91 * 24 * 60)
    db.flush()

    url = f"/api/tasks/suggestions?team_id={team_id}"
    response = client.get(url, headers=admin_h)
    assert response.status_code == 200, response.text
    items = response.json()
    assert [(row["text"]["en"], row["count"]) for row in items] == [
        ("Check belt", 3), ("Grease pump", 2), ("check belt", 1),
    ]
    assert items[0] == {
        "text": {"zh": "检查皮带", "sr": "Proveri traku", "en": "Check belt"},
        "source_lang": "en", "count": 3, "kind": "maintenance",
        "last_used": latest.recorded_at.isoformat().replace("+00:00", "Z"),
        "equipment": {"id": equipment.id, "code": "SUG-01", "source_lang": "en",
                      "name": {"zh": "泵", "sr": "Pumpa", "en": "Pump"}},
    }

    equipment.is_active = False
    db.flush()
    response = client.get(url + "&limit=1", headers=admin_h)
    assert response.status_code == 200, response.text
    assert response.json() == [items[0] | {"equipment": None}]


def test_suggestions_limit(client, admin_h, history):
    db, team_id, _, _, _, _, add = history
    for i in range(25):
        add(f"Job {i}", i + 1)
    db.flush()
    url = f"/api/tasks/suggestions?team_id={team_id}"
    for query, size in [("", 8), ("&limit=100", 20), ("&limit=0", 1)]:
        response = client.get(url + query, headers=admin_h)
        assert response.status_code == 200, response.text
        assert [row["text"]["en"] for row in response.json()] == [f"Job {i}" for i in range(size)]


def test_suggestions_team_permission(client, admin_h, leader_h):
    url = "/api/tasks/suggestions"
    teams = client.get("/api/teams", headers=admin_h).json()
    other_team = next(team["id"] for team in teams if team["code"] == "T2")
    denied = client.get(url, params={"team_id": other_team}, headers=leader_h)
    assert denied.status_code == 403
    assert denied.json()["detail"] == "not your team"
    assert client.get(url, headers=admin_h).status_code == 403
    my_team = next(team["id"] for team in teams if team["code"] == "T1")
    own = client.get(url, headers=leader_h)
    assert own.status_code == 200, own.text
    assert own.json() == client.get(url, params={"team_id": my_team}, headers=leader_h).json()
