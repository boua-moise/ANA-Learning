"""chrono général des entraînements et des examens

Revision ID: 0003
Revises: 0002
"""
import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("lessons", sa.Column("duration_minutes", sa.Integer(), nullable=True))
    op.add_column("exams", sa.Column("duration_minutes", sa.Integer(), nullable=True))
    op.add_column("attempts", sa.Column("deadline_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("attempts", "deadline_at")
    op.drop_column("exams", "duration_minutes")
    op.drop_column("lessons", "duration_minutes")
