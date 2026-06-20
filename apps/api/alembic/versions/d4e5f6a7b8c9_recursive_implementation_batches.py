"""recursive implementation batches

Revision ID: d4e5f6a7b8c9
Revises: c3d4e5f6a7b8
Create Date: 2026-06-19 22:30:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "d4e5f6a7b8c9"
down_revision = "c3d4e5f6a7b8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "design_scopes",
        sa.Column(
            "implementation_status",
            sa.String(length=30),
            nullable=False,
            server_default="not_started",
        ),
    )
    op.add_column(
        "design_scopes",
        sa.Column("implemented_revision", sa.Integer(), nullable=True),
    )
    op.create_table(
        "implementation_batches",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("project_id", sa.String(), nullable=False),
        sa.Column("root_scope_id", sa.String(), nullable=False),
        sa.Column("status", sa.String(length=40), nullable=False),
        sa.Column("design_snapshot", sa.JSON(), nullable=False),
        sa.Column("impact_analysis", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["root_scope_id"], ["design_scopes.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("implementation_runs") as batch_op:
        batch_op.add_column(sa.Column("batch_id", sa.String(), nullable=True))
        batch_op.add_column(
            sa.Column(
                "design_revision",
                sa.Integer(),
                nullable=False,
                server_default="1",
            )
        )
        batch_op.add_column(
            sa.Column("base_commit_sha", sa.String(length=100), nullable=True)
        )
        batch_op.add_column(
            sa.Column(
                "plan_type",
                sa.String(length=30),
                nullable=False,
                server_default="full",
            )
        )
        batch_op.create_foreign_key(
            "fk_implementation_runs_batch_id",
            "implementation_batches",
            ["batch_id"],
            ["id"],
            ondelete="SET NULL",
        )
    op.create_table(
        "implementation_dependencies",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("batch_id", sa.String(), nullable=False),
        sa.Column("implementation_id", sa.String(), nullable=False),
        sa.Column("depends_on_id", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["batch_id"], ["implementation_batches.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["implementation_id"], ["implementation_runs.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["depends_on_id"], ["implementation_runs.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("implementation_dependencies")
    with op.batch_alter_table("implementation_runs") as batch_op:
        batch_op.drop_constraint(
            "fk_implementation_runs_batch_id", type_="foreignkey"
        )
        batch_op.drop_column("plan_type")
        batch_op.drop_column("base_commit_sha")
        batch_op.drop_column("design_revision")
        batch_op.drop_column("batch_id")
    op.drop_table("implementation_batches")
    op.drop_column("design_scopes", "implemented_revision")
    op.drop_column("design_scopes", "implementation_status")
