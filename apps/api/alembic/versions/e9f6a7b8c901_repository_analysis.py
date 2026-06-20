"""repository analysis runs

Revision ID: e9f6a7b8c901
Revises: d7e4b2c19a63
Create Date: 2026-06-19 14:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "e9f6a7b8c901"
down_revision = "d7e4b2c19a63"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "repository_analysis_runs",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("project_id", sa.String(), nullable=False),
        sa.Column("root_scope_id", sa.String(), nullable=True),
        sa.Column("job_id", sa.String(), nullable=True),
        sa.Column("status", sa.String(length=40), nullable=False),
        sa.Column("progress", sa.Integer(), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("total_files", sa.Integer(), nullable=False),
        sa.Column("processed_files", sa.Integer(), nullable=False),
        sa.Column("discovered_nodes", sa.Integer(), nullable=False),
        sa.Column("source_fingerprint", sa.String(length=100), nullable=False),
        sa.Column("evidence_snapshot", sa.JSON(), nullable=False),
        sa.Column("failed_branches", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["root_scope_id"], ["design_scopes.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("repository_analysis_runs")
