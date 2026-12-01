from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from .. import shift_note_service
from ..db import get_db
from ..models import User
from ..schemas import ShiftNoteOut, ShiftNoteSlot, ShiftNoteWrite
from ..security import get_current_user

router = APIRouter(prefix="/api/shift-notes", tags=["shift-notes"])


@router.get("", response_model=ShiftNoteOut | None)
def get_note(target: Annotated[ShiftNoteSlot, Query()], db: Annotated[Session, Depends(get_db)],
             user: Annotated[User, Depends(get_current_user)]):
    return shift_note_service.get_note(db, user, target)


@router.put("", response_model=ShiftNoteOut | None)
def put_note(data: ShiftNoteWrite, db: Annotated[Session, Depends(get_db)],
             user: Annotated[User, Depends(get_current_user)]):
    return shift_note_service.put_note(db, user, data)
