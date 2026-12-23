"""période d'ouverture des entraînements et des examens

Revision ID: 0004
Revises: 0003
"""
import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    for table in ("lessons", "exams"):
        for column in ("opens_at", "closes_at"):
            op.add_column(table, sa.Column(column, sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    for table in ("lessons", "exams"):
        for column in ("closes_at", "opens_at"):
            op.drop_column(table, column)
