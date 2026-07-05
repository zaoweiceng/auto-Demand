"""project dependency baseline

Revision ID: g7h8i9j0k1l2
Revises: f7a8b9c0d1e2
Create Date: 2026-07-02 22:00:00.000000
"""

import sqlalchemy as sa
from alembic import op

revision = "g7h8i9j0k1l2"
down_revision = "f7a8b9c0d1e2"
branch_labels = None
depends_on = None


def _column_exists(table: str, column: str) -> bool:
    conn = op.get_bind()
    rows = conn.execute(
        sa.text(f"PRAGMA table_info({table})")
    ).mappings().all()
    return any(row["name"] == column for row in rows)


def upgrade() -> None:
    if not _column_exists("projects", "dependency_baseline"):
        op.add_column(
            "projects",
            sa.Column("dependency_baseline", sa.JSON, nullable=False, server_default="{}"),
        )


def downgrade() -> None:
    if _column_exists("projects", "dependency_baseline"):
        op.drop_column("projects", "dependency_baseline")
