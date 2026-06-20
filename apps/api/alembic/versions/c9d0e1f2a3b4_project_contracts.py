"""add project contracts and implementation plan fingerprints

Revision ID: c9d0e1f2a3b4
Revises: b8c9d0e1f2a3
"""

from alembic import op
import sqlalchemy as sa

revision = "c9d0e1f2a3b4"
down_revision = "b8c9d0e1f2a3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("implementation_runs") as batch:
        batch.add_column(sa.Column("planned_commit_sha", sa.String(100)))
        batch.add_column(sa.Column("contract_fingerprint", sa.String(100), nullable=False, server_default=""))
        batch.add_column(sa.Column("plan_fingerprint", sa.String(100), nullable=False, server_default=""))
        batch.add_column(sa.Column("contract_repair_attempts", sa.Integer(), nullable=False, server_default="0"))
    with op.batch_alter_table("implementation_batches") as batch:
        batch.add_column(sa.Column("contract_fingerprint", sa.String(100), nullable=False, server_default=""))
    with op.batch_alter_table("implementation_command_approvals") as batch:
        batch.add_column(sa.Column("source_commit_sha", sa.String(100)))
        batch.add_column(sa.Column("contract_fingerprint", sa.String(100), nullable=False, server_default=""))
        batch.add_column(sa.Column("plan_fingerprint", sa.String(100), nullable=False, server_default=""))
    op.execute(
        "UPDATE implementation_command_approvals "
        "SET status = 'stale' WHERE status = 'pending'"
    )
    op.create_table(
        "project_contract_revisions",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("project_id", sa.String(), sa.ForeignKey("projects.id", ondelete="CASCADE"), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("source_commit_sha", sa.String(100)),
        sa.Column("fingerprint", sa.String(100), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("project_contract_revisions")
    with op.batch_alter_table("implementation_command_approvals") as batch:
        batch.drop_column("plan_fingerprint")
        batch.drop_column("contract_fingerprint")
        batch.drop_column("source_commit_sha")
    with op.batch_alter_table("implementation_batches") as batch:
        batch.drop_column("contract_fingerprint")
    with op.batch_alter_table("implementation_runs") as batch:
        batch.drop_column("contract_repair_attempts")
        batch.drop_column("plan_fingerprint")
        batch.drop_column("contract_fingerprint")
        batch.drop_column("planned_commit_sha")
