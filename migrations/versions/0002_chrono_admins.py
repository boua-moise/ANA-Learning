"""chrono par question et comptes administrateurs

Revision ID: 0002
Revises: 0001
"""
import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def constraints(roles: str, rule: str) -> None:
    op.drop_constraint("ck_user_role", "users", type_="check")
    op.drop_constraint("ck_student_establishment", "users", type_="check")
    op.create_check_constraint("ck_user_role", "users", f"role in ({roles})")
    op.create_check_constraint("ck_student_establishment", "users", rule)


def upgrade() -> None:
    op.add_column("questions", sa.Column("time_limit_seconds", sa.Integer(), nullable=True))
    op.add_column("attempt_questions", sa.Column("opened_at", sa.DateTime(timezone=True), nullable=True))
    op.drop_column("exams", "duration_minutes")
    op.drop_column("attempts", "deadline_at")
    constraints("'student','admin','super_admin'", "role <> 'student' or establishment_id is not null")


def downgrade() -> None:
    op.execute("delete from users where role = 'admin' and id not in "
               "(select user_id from admin_logs union select user_id from import_logs)")
    constraints("'student','super_admin'", "role = 'super_admin' or establishment_id is not null")
    op.add_column("attempts", sa.Column("deadline_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("exams", sa.Column("duration_minutes", sa.Integer(), nullable=True))
    op.drop_column("attempt_questions", "opened_at")
    op.drop_column("questions", "time_limit_seconds")
