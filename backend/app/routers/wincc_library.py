"""推送曲线组和分析模板，个人曲线组仍走原接口。"""

from fastapi import APIRouter
from pydantic import Field, ValidationError, field_validator, model_validator
from sqlalchemy import select

from .. import permissions
from ..models import WinccLibrary
from ..wincc import library
from ..wincc.health_templates import BUILTINS, Names, StrictModel
from .wincc import DB, Edit, Target, View

router = APIRouter(prefix="/api/wincc/library", tags=["wincc"])


class LibraryInput(StrictModel):
    @model_validator(mode="wrap")
    @classmethod
    def validate_body(cls, value, handler):
        # 独立监控页按固定错误文字选择三语提示。
        try:
            return handler(value)
        except ValidationError:
            library.invalid()


class Content(LibraryInput):
    names: Names
    data: dict


class Create(Content):
    kind: library.Kind
    audience: library.Audience | None = None


class Builtin(Content):
    rev: int = Field(ge=0)


class Patch(LibraryInput):
    rev: int = Field(ge=1)
    names: Names | None = None
    data: dict | None = None
    audience: library.Audience | None = None

    @field_validator("names", "data")
    @classmethod
    def not_null(cls, value):
        if value is None:
            raise ValueError
        return value


@router.get("")
def listing(kind: library.Kind, db: DB, w: View, pid: Target):
    return library.items(db, w, pid, kind)


@router.get("/people")
def people(db: DB, w: View, uid: Edit, pid: Target):
    return library.people(db, w, pid)


@router.post("")
def create(body: Create, db: DB, w: View, uid: Edit, pid: Target):
    library.lock(db, pid)
    return library.save(db, w, pid, body)


def _original(db, w, pid, ident, rev):
    library.lock(db, pid)
    row = db.scalar(select(WinccLibrary).where(WinccLibrary.plant_id == pid, WinccLibrary.id == ident,
                                               WinccLibrary.code.is_(None)))
    if row is None or not library.visible(db, row, w):
        library.missing()
    permissions.require(library.editable(row, w))
    library.check_rev(row.rev, rev)
    return row


@router.put("/{id}")
def update(id: int, body: Patch, db: DB, w: View, uid: Edit, pid: Target):
    row = _original(db, w, pid, id, body.rev)
    return library.save(db, w, pid, body, row)


@router.delete("/{id}", status_code=204)
def delete(id: int, rev: int, db: DB, w: View, uid: Edit, pid: Target):
    library.remove(db, w, _original(db, w, pid, id, rev))


def _builtin(db, pid, code, rev):
    if code not in BUILTINS or code == "ballmill":
        library.missing()
    library.lock(db, pid)
    row = db.scalar(select(WinccLibrary).where(WinccLibrary.plant_id == pid, WinccLibrary.code == code))
    library.check_rev(row.rev if row else 0, rev)
    return row


@router.put("/builtin/{code}")
def customize(code: str, body: Builtin, db: DB, w: View, uid: Edit, pid: Target):
    return library.save(db, w, pid, body, _builtin(db, pid, code, body.rev), code)


@router.delete("/builtin/{code}")
def reset(code: str, rev: int, db: DB, w: View, uid: Edit, pid: Target):
    if row := _builtin(db, pid, code, rev):
        library.remove(db, w, row)
    return library.describe(None, w, code=code)
