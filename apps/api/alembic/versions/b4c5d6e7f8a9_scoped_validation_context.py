"""scoped validation interface contracts and context governance

Revision ID: b4c5d6e7f8a9
Revises: a3b4c5d6e7f8
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b4c5d6e7f8a9"
down_revision: str | None = "a3b4c5d6e7f8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("provider_configs") as batch:
        batch.add_column(
            sa.Column(
                "context_window_tokens",
                sa.Integer(),
                nullable=False,
                server_default="128000",
            )
        )
        batch.add_column(
            sa.Column(
                "output_reserve_tokens",
                sa.Integer(),
                nullable=False,
                server_default="8000",
            )
        )
    op.create_table(
        "interface_contract_revisions",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("project_id", sa.String(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("source_commit_sha", sa.String(length=100), nullable=True),
        sa.Column("fingerprint", sa.String(length=100), nullable=False),
        sa.Column("document", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
    )
    op.create_table(
        "deferred_interfaces",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("project_id", sa.String(), nullable=False),
        sa.Column("interface_id", sa.String(length=300), nullable=False),
        sa.Column("provider_scope_id", sa.String(), nullable=True),
        sa.Column("consumer_scope_id", sa.String(), nullable=True),
        sa.Column("signature", sa.Text(), nullable=False, server_default=""),
        sa.Column("status", sa.String(length=40), nullable=False, server_default="stubbed"),
        sa.Column("stub_paths", sa.JSON(), nullable=False),
        sa.Column("evidence_paths", sa.JSON(), nullable=False),
        sa.Column("source_run_id", sa.String(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["provider_scope_id"], ["design_scopes.id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["consumer_scope_id"], ["design_scopes.id"], ondelete="SET NULL"
        ),
        sa.UniqueConstraint(
            "project_id",
            "interface_id",
            "consumer_scope_id",
            name="uq_deferred_interface_consumer",
        ),
    )
    op.create_table(
        "context_summary_cache",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("project_id", sa.String(), nullable=False),
        sa.Column("content_type", sa.String(length=50), nullable=False),
        sa.Column("source_fingerprint", sa.String(length=100), nullable=False),
        sa.Column("prompt_version", sa.String(length=50), nullable=False, server_default="v1"),
        sa.Column("source_refs", sa.JSON(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("token_estimate", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "project_id",
            "content_type",
            "source_fingerprint",
            "prompt_version",
            name="uq_context_summary_source",
        ),
    )


def downgrade() -> None:
    raise RuntimeError("Scoped validation migration does not support downgrade")
