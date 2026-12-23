"""组卷、发卷、计时和作答。"""
import sqlalchemy as sa
from alembic import op

revision = "0059"
down_revision = "0058"
branch_labels = depends_on = None


def _roles(up):
    db = op.get_bind()
    roles = sa.table("roles", sa.column("id"), sa.column("code"), sa.column("permissions", sa.JSON))
    for ident, code, raw in db.execute(sa.select(roles)).all():
        perms = dict(raw or {})
        if up:
            perms["exam.assign"] = "dept" if code == "dept_admin" else "none"
        else:
            perms.pop("exam.assign", None)
        db.execute(roles.update().where(roles.c.id == ident).values(permissions=perms))


def upgrade():
    _roles(True)
    op.create_table('exams',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('department_id', sa.Integer(), nullable=False),
        sa.Column('title', sa.JSON(), nullable=False),
        sa.Column('status', sa.String(length=12), server_default='draft', nullable=False),
        sa.Column('opens_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('closes_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('duration_min', sa.Integer(), nullable=False),
        sa.Column('pass_percent', sa.Integer(), nullable=False),
        sa.Column('team_ids', sa.JSON(), nullable=False),
        sa.Column('worker_ids', sa.JSON(), nullable=False),
        sa.Column('langs', sa.JSON(), nullable=False),
        sa.Column('created_by', sa.Integer(), nullable=False),
        sa.Column('published_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('closed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('revision', sa.Integer(), server_default='1', nullable=False),
        sa.CheckConstraint("status IN ('draft','published','closed')", name=op.f('ck_exams_status')),
        sa.CheckConstraint('duration_min BETWEEN 1 AND 600', name=op.f('ck_exams_duration')),
        sa.CheckConstraint('pass_percent BETWEEN 0 AND 100', name=op.f('ck_exams_pass_percent')),
        sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_exams_created_by_users')),
        sa.ForeignKeyConstraint(['department_id'], ['departments.id'], name=op.f('fk_exams_department_id_departments')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_exams'))
    )
    op.create_index('ix_exams_close', 'exams', ['status', 'closes_at'], unique=False)
    op.create_index(op.f('ix_exams_department_id'), 'exams', ['department_id'], unique=False)
    op.create_table('exam_assignments',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('exam_id', sa.Integer(), nullable=False),
        sa.Column('worker_id', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(length=12), server_default='assigned', nullable=False),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('deadline_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('submitted_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('submit_kind', sa.String(length=6), nullable=True),
        sa.Column('option_order', sa.JSON(), nullable=True),
        sa.Column('session', sa.String(length=36), nullable=True),
        sa.Column('withdraw_reason', sa.Text(), nullable=True),
        sa.CheckConstraint("status IN ('assigned','in_progress','submitted','absent','withdrawn')", name=op.f('ck_exam_assignments_status')),
        sa.CheckConstraint("submit_kind IN ('manual','auto')", name=op.f('ck_exam_assignments_submit_kind')),
        sa.ForeignKeyConstraint(['exam_id'], ['exams.id'], name=op.f('fk_exam_assignments_exam_id_exams')),
        sa.ForeignKeyConstraint(['worker_id'], ['workers.id'], name=op.f('fk_exam_assignments_worker_id_workers')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_exam_assignments')),
        sa.UniqueConstraint('exam_id', 'worker_id', name=op.f('uq_exam_assignments_exam_id'))
    )
    op.create_index('ix_exam_assignments_due', 'exam_assignments', ['status', 'deadline_at'], unique=False)
    op.create_index(op.f('ix_exam_assignments_worker_id'), 'exam_assignments', ['worker_id'], unique=False)
    op.create_table('exam_items',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('exam_id', sa.Integer(), nullable=False),
        sa.Column('position', sa.Integer(), nullable=False),
        sa.Column('question_id', sa.Integer(), nullable=False),
        sa.Column('version_id', sa.Integer(), nullable=True),
        sa.Column('review_id', sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(['exam_id'], ['exams.id'], name=op.f('fk_exam_items_exam_id_exams')),
        sa.ForeignKeyConstraint(['question_id'], ['exam_questions.id'], name=op.f('fk_exam_items_question_id_exam_questions')),
        sa.ForeignKeyConstraint(['review_id'], ['exam_reviews.id'], name=op.f('fk_exam_items_review_id_exam_reviews')),
        sa.ForeignKeyConstraint(['version_id'], ['exam_question_versions.id'], name=op.f('fk_exam_items_version_id_exam_question_versions')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_exam_items')),
        sa.UniqueConstraint('exam_id', 'position', name=op.f('uq_exam_items_exam_id')),
        sa.UniqueConstraint('exam_id', 'question_id', name='uq_exam_items_question')
    )
    op.create_table('exam_answers',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('assignment_id', sa.Integer(), nullable=False),
        sa.Column('item_id', sa.Integer(), nullable=False),
        sa.Column('value', sa.JSON(none_as_null=True), nullable=True),
        sa.Column('seq', sa.Integer(), nullable=False),
        sa.Column('saved_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['assignment_id'], ['exam_assignments.id'], name=op.f('fk_exam_answers_assignment_id_exam_assignments')),
        sa.ForeignKeyConstraint(['item_id'], ['exam_items.id'], name=op.f('fk_exam_answers_item_id_exam_items')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_exam_answers')),
        sa.UniqueConstraint('assignment_id', 'item_id', name=op.f('uq_exam_answers_assignment_id'))
    )


def downgrade():
    for table in ("exam_answers", "exam_assignments", "exam_items", "exams"):
        op.drop_table(table)
    _roles(False)
