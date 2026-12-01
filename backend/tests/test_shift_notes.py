from datetime import date, datetime, timedelta

import pytest
from app import (
    schedule_service,
    shift_note_service,
    translation_service,
    translator,
    usage,
)
from app.db import SessionLocal
from app.models import AuditLog, Role, ShiftNote, User, Worker
from app.routers import handover, handover_report
from sqlalchemy import select

from tests.conftest import login

URL = "/api/shift-notes"
DAY = date(2026, 12, 1)


def request(client, method, path, headers, status=200, **kwargs):
    response = client.request(method, path, headers=headers, **kwargs)
    assert response.status_code == status, response.text
    return response.json()


def target(team_id, day=DAY, kind="day"):
    return {"team_id": team_id, "shift_date": str(day), "shift_kind": kind}


def put(client, headers, slot, content, status=200, lang="en"):
    return request(client, "PUT", URL, headers, status, json={**slot, "content": content, "lang": lang})


@pytest.fixture
def clock(monkeypatch):
    now = [datetime(2026, 12, 1, 8)]  # noqa: DTZ001 - factory local time
    for module in (schedule_service, shift_note_service, handover, handover_report):
        monkeypatch.setattr(module, "local_now", lambda: now[0])
    return now


@pytest.fixture
def teams():
    with SessionLocal() as db:
        sched = schedule_service.load_schedule(db)
        main = sched.main_team_on(DAY, "day")
        previous = [t.id for t in sched.teams_on(DAY, "night", main.dept)]
        group = [t.id for t in sched.group_of(main, DAY, "day")]
    assert len(group) > 1 and previous and not (set(previous) & set(group))
    return group, previous


def test_write_translate_delete_and_audit(client, admin_h, clock, teams, monkeypatch):
    slot = target(teams[0][0])
    assert request(client, "GET", URL, admin_h, params=slot) is None
    assert put(client, admin_h, slot, "a" * 3001, 422)
    note = put(client, admin_h, slot, "   Check the mill\nKeep the walkway clear.   ")
    assert note["content"] == {"zh": None, "sr": None, "en": "Check the mill\nKeep the walkway clear."}
    assert note["translation_status"] == "pending" and note["can_edit"]
    assert note["updated_by_name"]
    ident = note["id"]

    def fake_translate(src, glossary, *, client):
        return translator.Translation(source_lang="en", en=src, zh="检查磨机", sr="Proverite mlin")

    with monkeypatch.context() as patch:
        patch.setattr(translator, "is_configured", lambda: True)
        patch.setattr(translator, "translate", fake_translate)
        assert translation_service.translate_shift_note(ident) == "done"
    translated = request(client, "GET", URL, admin_h, params=slot)
    assert translated["content"]["zh"] == "检查磨机"
    assert translated["content"]["sr"] == "Proverite mlin"
    assert translated["updated_at"] == note["updated_at"]
    assert put(client, admin_h, slot, note["content"]["en"])["translation_status"] == "done"

    updated = put(client, admin_h, slot, "  Проверите траку  ", lang="sr")
    assert updated["id"] == ident
    assert updated["translation_status"] == "pending"
    assert updated["content"] == {"zh": None, "sr": "Proverite traku", "en": None}
    with SessionLocal() as db:
        row = db.get(ShiftNote, ident)
        assert usage.user_refs(db, row.created_by)["shift_notes"] == 2

    assert put(client, admin_h, slot, " \n ") is None
    assert request(client, "GET", URL, admin_h, params=slot) is None
    with SessionLocal() as db:
        assert db.get(ShiftNote, ident) is None
        entries = db.scalars(select(AuditLog).where(AuditLog.entity == "shift_note",
                                                   AuditLog.entity_id == str(ident)).order_by(AuditLog.id)).all()
        assert {"create", "translate", "update", "delete"} <= {entry.action for entry in entries}
        assert entries[-1].action == "delete" and entries[-1].old_value == "Proverite traku"


def test_permissions_and_cutoffs(client, admin_h, leader_h, clock, teams):
    group, previous = teams
    with SessionLocal() as db:
        sched = schedule_service.load_schedule(db)
        leader = db.scalar(select(User).where(User.username == "t1_leader1"))
        own = leader.team_id
        member_role = db.scalar(select(Role.id).where(Role.code == "member"))
        start, end = sched.shift_window(DAY, "day")
    # Use another seeded login, with the member role applied to its linked worker.
    member_h = login(client, "day_leader2", "day_leader2")
    with SessionLocal() as db:
        account = db.scalar(select(User).where(User.username == "day_leader2"))
        worker = db.get(Worker, account.worker_id)
        original_role, worker_id = worker.role_id, worker.id
        worker.role_id = member_role
        db.commit()
    own_slot = target(own)
    other = next(tid for tid in [*group, *previous] if tid != own and tid not in group)
    try:
        assert put(client, member_h, target(group[1]), "Member", 403) == {"detail": "not your team"}
        assert request(client, "GET", URL, member_h, params=target(group[1])) is None
        request(client, "GET", URL, member_h, 403, params=target(other))
        put(client, leader_h, target(other), "Other team", 403)
        clock[0] = start - timedelta(seconds=1)
        assert put(client, leader_h, own_slot, "Future", 400) == {"detail": "shift has not started"}
        put(client, admin_h, own_slot, "Future", 400)
        clock[0] = start
        put(client, leader_h, own_slot, "Started")
        clock[0] = end + timedelta(hours=12)
        put(client, leader_h, own_slot, "At the deadline")
        clock[0] += timedelta(seconds=1)
        assert put(client, leader_h, own_slot, "Closed", 409) == {"detail": "shift note is closed"}
        assert not request(client, "GET", URL, leader_h, params=own_slot)["can_edit"]
        assert put(client, admin_h, own_slot, "Admin edit")["can_edit"]
        put(client, admin_h, own_slot, "")
    finally:
        with SessionLocal() as db:
            db.get(Worker, worker_id).role_id = original_role
            db.commit()


def test_board_and_report(client, admin_h, clock, teams):
    group, previous = teams
    main, merged = group[:2]
    slots = [target(main), target(merged), target(previous[0], kind="night"), target(previous[0])]
    try:
        for slot, content in zip(slots, ["Main note", "Merged note", "Incoming note", "Unrelated note"]):
            put(client, admin_h, slot, content)
        board = request(client, "GET", "/api/board", admin_h, params={"team_id": merged})
        assert [note["team_id"] for note in board["notes"]] == [main, merged]
        assert [note["content"]["en"] for note in board["prev_notes"]] == ["Incoming note"]
        assert board["note_edit_team_ids"] == group
        with SessionLocal() as db:
            receiving_leader = db.scalar(select(User.username).where(User.team_id == main).order_by(User.id))
        leader_h = login(client, receiving_leader, receiving_leader)
        receiving_board = request(client, "GET", "/api/board", leader_h, params={"team_id": main})
        assert [note["content"]["en"] for note in receiving_board["prev_notes"]] == ["Incoming note"]
        assert not receiving_board["prev_notes"][0]["can_edit"]
        report = request(client, "GET", "/api/handover-report", admin_h, params=target(merged))
        assert [note["content"]["en"] for note in report["notes"]] == ["Main note", "Merged note"]
    finally:
        for slot in slots:
            put(client, admin_h, slot, "")


def test_cutoff_across_dst(client, admin_h, leader_h, clock):
    with SessionLocal() as db:
        own = db.scalar(select(User.team_id).where(User.username == "t1_leader1"))
    slot = target(own, date(2026, 10, 24), "middle")
    # Belgrade falls back overnight. Twelve hours after 23:00 lands at 10:00.
    clock[0] = datetime(2026, 10, 25, 10)  # noqa: DTZ001 - factory local time
    put(client, leader_h, slot, "At the DST deadline")
    clock[0] += timedelta(seconds=1)
    try:
        put(client, leader_h, slot, "Over the DST deadline", 409)
    finally:
        put(client, admin_h, slot, "")


def test_translation_failure_retry_and_stale_write(client, admin_h, clock, teams, monkeypatch):
    slot = target(teams[0][0])
    note = put(client, admin_h, slot, "Old original")
    ident = note["id"]

    def fail(src, glossary, *, client):
        raise translator.TranslationError("mock failure")

    monkeypatch.setattr(translator, "is_configured", lambda: True)
    monkeypatch.setattr(translator, "translate", fail)
    try:
        assert translation_service.translate_shift_note(ident) == "failed"
        seen = []
        monkeypatch.setattr(translation_service, "enqueue_shift_note", seen.append)
        for enqueue in ("enqueue", "enqueue_project", "enqueue_equipment", "enqueue_part", "enqueue_log"):
            monkeypatch.setattr(translation_service, enqueue, lambda _: None)
        translation_service.retry_pending()
        assert ident in seen

        def replace_original(src, glossary, **kwargs):
            put(client, admin_h, slot, "New original")
            return translator.Translation(source_lang="en", en=src, zh="旧原文", sr="Stari original")

        monkeypatch.setattr(translator, "translate", replace_original)
        assert translation_service.translate_shift_note(ident) == "stale"
        current = request(client, "GET", URL, admin_h, params=slot)
        assert current["content"] == {"en": "New original", "zh": None, "sr": None}
        assert current["translation_status"] == "pending"
    finally:
        put(client, admin_h, slot, "")
