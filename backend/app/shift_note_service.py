"""Shift note visibility, editing windows and audited writes."""

from datetime import timedelta
from threading import Lock

from fastapi import HTTPException
from sqlalchemy import or_, select

from . import audit, permissions, translation_service, translator
from .models import ShiftNote, User, utcnow
from .schedule_service import load_schedule, local_now
from .schemas import ShiftNoteOut, ShiftNoteSlot, ShiftNoteWrite, Trilingual
from .task_service import to_utc

# Serialize writes to the same store, including translation writeback, in the app's single process.
write_lock = Lock()


def _edit_error(sched, who, now, slot, team_id):
    if not who.team_ok("task.create", team_id):
        return HTTPException(403, "not your team")
    start, end = map(to_utc, sched.shift_window(*slot))
    now = to_utc(now)
    if now < start:
        return HTTPException(400, "shift has not started")
    if not who.is_admin and now > end + timedelta(hours=12):
        return HTTPException(409, "shift note is closed")
    return None


def can_edit(sched, who, now, slot, team_id):
    return _edit_error(sched, who, now, slot, team_id) is None


def _out(note, name, editable):
    return ShiftNoteOut(
        id=note.id, team_id=note.team_id, shift_date=note.shift_date, shift_kind=note.shift_kind,
        content=Trilingual(zh=note.content_zh, sr=note.content_sr, en=note.content_en),
        source_lang=note.source_lang, translation_status=note.translation_status,
        updated_by_name=name, updated_at=note.updated_at, can_edit=editable,
    )


def _in_slot(slot, team_ids):
    day, kind = slot
    return (ShiftNote.shift_date == day) & (ShiftNote.shift_kind == kind) & ShiftNote.team_id.in_(team_ids)


def read_slots(db, sched, who, now, slots):
    """Read all requested notes and their authors together, preserving the board's group order."""
    rows = db.execute(select(ShiftNote, User.full_name).join(User, User.id == ShiftNote.updated_by)
                      .where(or_(*(_in_slot(slot, ids) for slot, ids in slots))))
    by_key = {(note.shift_date, note.shift_kind, note.team_id): (note, name) for note, name in rows}
    return [
        [_out(*by_key[(*slot, tid)], can_edit(sched, who, now, slot, tid))
         for tid in ids if (*slot, tid) in by_key]
        for slot, ids in slots
    ]


def get_note(db, user, target: ShiftNoteSlot):
    who = permissions.who(db, user)
    visible = who.visible_team_ids()
    if visible is not None and target.team_id not in visible:
        raise HTTPException(403, "not your team")
    notes, = read_slots(db, load_schedule(db), who, local_now(),
                        [((target.shift_date, target.shift_kind), [target.team_id])])
    return notes[0] if notes else None


def put_note(db, user, data: ShiftNoteWrite):
    who = permissions.who(db, user)
    sched = load_schedule(db)
    slot = data.shift_date, data.shift_kind
    with write_lock:
        error = _edit_error(sched, who, local_now(), slot, data.team_id)
        if error:
            raise error
        if sched.team(data.team_id) is None:
            raise HTTPException(404, "team not found")

        note = db.scalar(select(ShiftNote).where(_in_slot(slot, [data.team_id])))
        context = {"team_id": data.team_id, "shift_date": str(data.shift_date), "shift_kind": data.shift_kind}
        if not data.content:
            if note is not None:
                audit.log(db, user_id=user.id, action="delete", entity="shift_note", entity_id=note.id,
                          field="content", old=getattr(note, f"content_{note.source_lang}"),
                          extra=context | {"source_lang": note.source_lang})
                db.delete(note)
                db.commit()
            return None

        content = translator.to_latin(data.content) if data.lang == "sr" else data.content
        # Saving the same original should keep the existing translations.
        if note is not None and note.source_lang == data.lang and getattr(note, f"content_{data.lang}") == content:
            name = db.scalar(select(User.full_name).where(User.id == note.updated_by))
            return _out(note, name, True)
        changes = {f"content_{lang}": content if lang == data.lang else None for lang in translator.LANGS}
        changes.update(source_lang=data.lang, translation_status="pending")
        if note is None:
            note = ShiftNote(team_id=data.team_id, shift_date=data.shift_date, shift_kind=data.shift_kind,
                             created_by=user.id, updated_by=user.id, **changes)
            db.add(note)
            db.flush()
            audit.log(db, user_id=user.id, action="create", entity="shift_note", entity_id=note.id,
                      field="content", new=content, extra=context | {"source_lang": data.lang})
        else:
            audit.log_changes(db, note, changes, user_id=user.id, entity="shift_note", entity_id=note.id)
            note.updated_by = user.id
            note.updated_at = utcnow()
        result = _out(note, user.full_name, True)
        db.commit()
    translation_service.enqueue_shift_note(result.id)
    return result
