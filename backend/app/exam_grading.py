"""按发布版本和本场更正即时判分。批量读取后，判分、汇总不访问数据库。"""
import hashlib
import json
import re
import unicodedata
from collections import Counter, defaultdict
from functools import cached_property

from sqlalchemy import select

from .exam_bank import LANGS
from .models import Exam, ExamAnswer, ExamAssignment, ExamItem, ExamQuestionVersion, ExamRuling
from .translator import to_latin


def norm(s):
    s = to_latin(unicodedata.normalize("NFC", s).replace("µ", "μ"))
    s = re.sub(r"(?<=\d),(?=\d)", ".", "".join(s.split())).rstrip(".。")
    return s.casefold() if len(s) >= 4 and s.isalpha() else s


def digest(value):
    return hashlib.sha256(json.dumps(value, separators=(",", ":")).encode()).hexdigest()


def answer_key(value):
    return digest([norm(s) for s in value])


def effective(item, data):
    return (item.override or {}).get("answer", data["answer"])


class Question:
    def __init__(self, item, version):
        self.id, self.no, self.version = item.id, item.position, version
        self.data = version.content
        self.kind = self.data["type"]
        self.answer = effective(item, self.data)
        self.void = bool(item.override and item.override.get("void"))
        self.rulings = {}
        if self.kind == "blank":
            self.accept = [set(map(norm, group)) for group in self.answer]

    def state(self, value, *, auto_only=False):
        if self.void:
            return "void"
        if value is None:
            return "blank"
        if self.kind == "blank":
            parts = [norm(s) for s in value]
            if not all(parts):
                return "wrong" if any(parts) else "blank"
            if len(parts) == len(self.accept) and all(s in group for s, group in zip(parts, self.accept)):
                return "correct"
            rule = None if auto_only else self.rulings.get(digest(parts))
            if rule is None:
                return "pending"
            correct = rule.correct
        elif self.kind == "multi":
            correct = sorted(value) == sorted(self.answer)
        else:
            correct = value == self.answer
        return "correct" if correct else "wrong"


def score(states, pass_percent):
    counts = Counter(states)
    total = sum(counts.values()) - counts["void"]
    correct, pending = counts["correct"], counts["pending"]
    passed = correct * 100 >= pass_percent * total
    if not passed and (correct + pending) * 100 >= pass_percent * total:
        passed = None
    return dict(correct=correct, total=total, percent=correct * 100 // total, pending=pending, passed=passed)


def category_key(category):
    return tuple(category[l] for l in LANGS)


class Sheet:
    def __init__(self, questions, values, pass_percent):
        self.questions, self.values = questions, values
        self.states = {q.id: q.state(values.get(q.id)) for q in questions}
        self.score = score(self.states.values(), pass_percent)

    @cached_property
    def by_category(self):
        groups = {}
        for q in self.questions:
            if q.void:
                continue
            cat = q.data["category"]
            row = groups.setdefault(category_key(cat), dict(category=cat, correct=0, total=0, pending=0))
            row["total"] += 1
            state = self.states[q.id]
            if state in ("correct", "pending"):
                row[state] += 1
        return list(groups.values())

    @cached_property
    def basis(self):
        # 即使得分相同，错题或正确选项变化也会影响评语。
        return digest([(q.id, self.states[q.id], q.answer) for q in self.questions])


def submitted(now):
    a = ExamAssignment
    return (a.status == "submitted") | ((a.status == "in_progress") & (a.deadline_at <= now))


def closed(now):
    return (Exam.status == "closed") | ((Exam.status == "published") & (Exam.closes_at <= now))


class Batch:
    def __init__(self, db, exam_ids, assignment_ids, rows=None, *, blanks_only=False):
        self.questions = defaultdict(list)
        self.values = defaultdict(dict)
        if not exam_ids:
            return
        if rows is None:
            rows = db.execute(select(ExamItem, ExamQuestionVersion).join(ExamQuestionVersion)
                              .where(ExamItem.exam_id.in_(exam_ids)).order_by(ExamItem.position))
        blanks = {}
        for item, version in rows:
            if blanks_only and (version.content["type"] != "blank" or (item.override or {}).get("void")):
                continue
            q = Question(item, version)
            self.questions[item.exam_id].append(q)
            if q.kind == "blank" and not q.void:
                blanks[q.id] = q
        if blanks:
            for rule in db.scalars(select(ExamRuling).where(ExamRuling.item_id.in_(blanks))):
                blanks[rule.item_id].rulings[rule.answer_key] = rule
        a = ExamAnswer
        stmt = select(a.assignment_id, a.item_id, a.value).where(a.assignment_id.in_(assignment_ids),
                                                                a.value.is_not(None))
        if blanks_only:
            if not blanks:
                return
            stmt = stmt.where(a.item_id.in_(blanks)).order_by(a.id)
        for assignment, item, value in db.execute(stmt):
            self.values[assignment][item] = value

    def sheet(self, exam, assignment_id):
        return Sheet(self.questions[exam.id], self.values[assignment_id], exam.pass_percent)


def pending_counts(db, exam_ids, now, rows=None):
    counts = Counter()
    if exam_ids:
        ids = select(ExamAssignment.id).where(ExamAssignment.exam_id.in_(exam_ids), submitted(now))
        batch = Batch(db, exam_ids, ids, rows, blanks_only=True)
        blanks = {q.id: (eid, q) for eid, questions in batch.questions.items()
                  for q in questions}
        for values in batch.values.values():
            for ident, value in values.items():
                eid, q = blanks[ident]
                counts[eid] += q.state(value) == "pending"
    return counts
