"""add recursive expansion auto approval

Revision ID: d7e4b2c19a63
Revises: c3a91de52b70
Create Date: 2026-06-19 00:20:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "d7e4b2c19a63"
down_revision = "c3a91de52b70"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "design_expansion_runs",
        sa.Column(
            "auto_approve_descendants",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )


def downgrade() -> None:
    op.drop_column("design_expansion_runs", "auto_approve_descendants")
