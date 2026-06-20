"""add project action workbench

Revision ID: b8c9d0e1f2a3
Revises: a7b8c9d0e1f2
"""

from alembic import op
import sqlalchemy as sa

revision = "b8c9d0e1f2a3"
down_revision = "a7b8c9d0e1f2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "project_action_runs",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("project_id", sa.String(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("job_id", sa.String(), sa.ForeignKey("jobs.id", ondelete="SET NULL")),
        sa.Column("action_type", sa.String(80), nullable=False),
        sa.Column("instruction", sa.Text(), nullable=False, server_default=""),
        sa.Column("status", sa.String(11), nullable=False, server_default="queued"),
        sa.Column("stage", sa.String(40), nullable=False, server_default="draft"),
        sa.Column("plan", sa.JSON(), nullable=False),
        sa.Column("excluded_files", sa.JSON(), nullable=False),
        sa.Column("source_fingerprint", sa.String(100), nullable=False, server_default=""),
        sa.Column("impact_analysis", sa.JSON(), nullable=False),
        sa.Column("branch", sa.String(300)),
        sa.Column("commit_sha", sa.String(100)),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("repair_attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_repairs", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("last_failure", sa.JSON()),
        sa.Column("auto_command_review", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "project_action_command_runs",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("project_action_id", sa.String(), sa.ForeignKey("project_action_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("command", sa.Text(), nullable=False),
        sa.Column("exit_code", sa.Integer()),
        sa.Column("output", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "project_action_command_approvals",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("project_action_id", sa.String(), sa.ForeignKey("project_action_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("command", sa.Text(), nullable=False),
        sa.Column("command_hash", sa.String(100), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False, server_default=""),
        sa.Column("impact", sa.Text(), nullable=False, server_default=""),
        sa.Column("risk", sa.String(40), nullable=False, server_default="approval_required"),
        sa.Column("status", sa.String(40), nullable=False, server_default="pending"),
        sa.Column("execution_output", sa.Text(), nullable=False, server_default=""),
        sa.Column("exit_code", sa.Integer()),
        sa.Column("executed_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("project_action_command_approvals")
    op.drop_table("project_action_command_runs")
    op.drop_table("project_action_runs")
