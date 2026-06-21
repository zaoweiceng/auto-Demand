"""add project action solution choices

Revision ID: d0e1f2a3b4c5
Revises: c9d0e1f2a3b4
"""

from alembic import op
import sqlalchemy as sa

revision = "d0e1f2a3b4c5"
down_revision = "c9d0e1f2a3b4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("project_action_runs") as batch:
        batch.add_column(
            sa.Column("solution_options", sa.JSON(), nullable=False, server_default="[]")
        )
        batch.add_column(sa.Column("selected_solution", sa.JSON()))


def downgrade() -> None:
    with op.batch_alter_table("project_action_runs") as batch:
        batch.drop_column("selected_solution")
        batch.drop_column("solution_options")
