"""administrateurs rattachés à des établissements

Revision ID: 0005
Revises: 0004
"""
import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def roles(values: str) -> None:
    op.drop_constraint("ck_user_role", "users", type_="check")
    op.create_check_constraint("ck_user_role", "users", f"role in ({values})")


def upgrade() -> None:
    op.create_table(
        "admin_establishments",
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("establishment_id", sa.Integer(), sa.ForeignKey("establishments.id", ondelete="CASCADE"),
                  primary_key=True),
    )
    roles("'student','admin','school_admin','super_admin'")


def downgrade() -> None:
    op.execute("update users set role = 'admin' where role = 'school_admin'")
    roles("'student','admin','super_admin'")
    op.drop_table("admin_establishments")
