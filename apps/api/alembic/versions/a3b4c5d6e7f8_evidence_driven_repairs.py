"""evidence driven project repairs and capability revisions

Revision ID: a3b4c5d6e7f8
Revises: f2a3b4c5d6e7
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a3b4c5d6e7f8"
down_revision: str | None = "f2a3b4c5d6e7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "shared_capability_revisions",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("project_id", sa.String(), nullable=False),
        sa.Column("capability_id", sa.String(), nullable=True),
        sa.Column("project_action_id", sa.String(), nullable=True),
        sa.Column("action", sa.String(length=20), nullable=False),
        sa.Column("before", sa.JSON(), nullable=True),
        sa.Column("after", sa.JSON(), nullable=True),
        sa.Column("commit_sha", sa.String(length=100), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["capability_id"], ["shared_capabilities.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["project_action_id"], ["project_action_runs.id"], ondelete="SET NULL"
        ),
    )
    op.create_table(
        "project_action_repair_rounds",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("project_action_id", sa.String(), nullable=False),
        sa.Column("round_number", sa.Integer(), nullable=False),
        sa.Column("diagnosis", sa.JSON(), nullable=False),
        sa.Column("strategy", sa.String(length=80), nullable=False, server_default=""),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("failure_signature", sa.String(length=100), nullable=False),
        sa.Column("patch_fingerprint", sa.String(length=100), nullable=False),
        sa.Column("plan", sa.JSON(), nullable=False),
        sa.Column("validation_result", sa.JSON(), nullable=True),
        sa.Column("progress", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("status", sa.String(length=40), nullable=False, server_default="generated"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["project_action_id"], ["project_action_runs.id"], ondelete="CASCADE"
        ),
    )
    with op.batch_alter_table("project_action_runs") as batch:
        batch.add_column(sa.Column("repair_state", sa.JSON(), nullable=False, server_default="{}"))
        batch.add_column(sa.Column("repair_started_at", sa.DateTime(timezone=True), nullable=True))
        batch.alter_column("max_repairs", server_default="8")
    op.execute("UPDATE project_action_runs SET max_repairs = 8 WHERE max_repairs = 3")
    with op.batch_alter_table("implementation_runs") as batch:
        batch.alter_column(
            "max_repairs",
            existing_type=sa.Integer(),
            server_default="8",
        )
    op.execute("UPDATE implementation_runs SET max_repairs = 8 WHERE max_repairs = 3")


def downgrade() -> None:
    raise RuntimeError("Evidence driven repair migration does not support downgrade")
