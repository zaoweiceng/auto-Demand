"""capability entity binding and external testing

Revision ID: f7a8b9c0d1e2
Revises: b4c5d6e7f8a9
Create Date: 2026-07-01 12:00:00.000000
"""

import sqlalchemy as sa
from alembic import op

revision = "f7a8b9c0d1e2"
down_revision = "b4c5d6e7f8a9"
branch_labels = None
depends_on = None


def _column_exists(table: str, column: str) -> bool:
    conn = op.get_bind()
    rows = conn.execute(
        sa.text(f"PRAGMA table_info({table})")
    ).mappings().all()
    return any(row["name"] == column for row in rows)


def _table_exists(table: str) -> bool:
    conn = op.get_bind()
    result = conn.execute(
        sa.text("SELECT name FROM sqlite_master WHERE type='table' AND name=:name"),
        {"name": table},
    ).scalar()
    return result is not None


def upgrade() -> None:
    if not _column_exists("shared_capabilities", "availability_status"):
        op.add_column(
            "shared_capabilities",
            sa.Column("availability_status", sa.String(30), nullable=False, server_default="unknown"),
        )
    if not _column_exists("shared_capabilities", "bound_scope_id"):
        op.add_column(
            "shared_capabilities",
            sa.Column(
                "bound_scope_id",
                sa.String,
                sa.ForeignKey("design_scopes.id", ondelete="SET NULL"),
                nullable=True,
            ),
        )
    if not _table_exists("capability_tests"):
        op.create_table(
            "capability_tests",
            sa.Column("id", sa.String, primary_key=True),
            sa.Column(
                "capability_id",
                sa.String,
                sa.ForeignKey("shared_capabilities.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("test_type", sa.String(30), nullable=False),
            sa.Column("test_content", sa.Text, nullable=False),
            sa.Column("description", sa.Text, nullable=False, server_default=""),
            sa.Column(
                "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
            ),
            sa.Column(
                "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
            ),
        )
    if not _table_exists("capability_test_runs"):
        op.create_table(
            "capability_test_runs",
            sa.Column("id", sa.String, primary_key=True),
            sa.Column(
                "test_id",
                sa.String,
                sa.ForeignKey("capability_tests.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "capability_id",
                sa.String,
                sa.ForeignKey("shared_capabilities.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("status", sa.String(30), nullable=False),
            sa.Column("output", sa.Text, nullable=True),
            sa.Column("error", sa.Text, nullable=True),
            sa.Column("duration_ms", sa.Integer, nullable=True),
            sa.Column(
                "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
            ),
            sa.Column(
                "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
            ),
        )


def downgrade() -> None:
    if _table_exists("capability_test_runs"):
        op.drop_table("capability_test_runs")
    if _table_exists("capability_tests"):
        op.drop_table("capability_tests")
    if _column_exists("shared_capabilities", "bound_scope_id"):
        op.drop_column("shared_capabilities", "bound_scope_id")
    if _column_exists("shared_capabilities", "availability_status"):
        op.drop_column("shared_capabilities", "availability_status")
