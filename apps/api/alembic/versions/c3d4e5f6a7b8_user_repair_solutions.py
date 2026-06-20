"""user repair solution choices

Revision ID: c3d4e5f6a7b8
Revises: b2c3d4e5f6a7
Create Date: 2026-06-19 21:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "c3d4e5f6a7b8"
down_revision = "b2c3d4e5f6a7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "implementation_runs",
        sa.Column("solution_options", sa.JSON(), nullable=False, server_default="[]"),
    )
    op.add_column(
        "implementation_runs",
        sa.Column("selected_solution", sa.JSON(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("implementation_runs", "selected_solution")
    op.drop_column("implementation_runs", "solution_options")
