"""command auto review

Revision ID: a7b8c9d0e1f2
Revises: f6a7b8c9d0e1
Create Date: 2026-06-20 09:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "a7b8c9d0e1f2"
down_revision = "f6a7b8c9d0e1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "implementation_runs",
        sa.Column(
            "auto_command_review",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.add_column(
        "implementation_command_approvals",
        sa.Column("auto_review", sa.JSON(), nullable=True),
    )
    op.add_column(
        "implementation_command_approvals",
        sa.Column("auto_reviewed_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("implementation_command_approvals", "auto_reviewed_at")
    op.drop_column("implementation_command_approvals", "auto_review")
    op.drop_column("implementation_runs", "auto_command_review")
