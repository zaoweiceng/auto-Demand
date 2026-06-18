"""implementation queue fields

Revision ID: 8c7d5e2f4a91
Revises: 4904a16492cd
Create Date: 2026-06-17 16:55:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "8c7d5e2f4a91"
down_revision = "4904a16492cd"
branch_labels = None
depends_on = None


def upgrade() -> None:
    connection = op.get_bind()
    existing = {
        column["name"]
        for column in sa.inspect(connection).get_columns("implementation_runs")
    }
    columns = (
        ("priority", "0"),
        ("attempts", "0"),
        ("max_attempts", "3"),
    )
    for name, default in columns:
        if name not in existing:
            op.add_column(
                "implementation_runs",
                sa.Column(name, sa.Integer(), nullable=False, server_default=default),
            )


def downgrade() -> None:
    connection = op.get_bind()
    existing = {
        column["name"]
        for column in sa.inspect(connection).get_columns("implementation_runs")
    }
    for name in ("max_attempts", "attempts", "priority"):
        if name in existing:
            op.drop_column("implementation_runs", name)
