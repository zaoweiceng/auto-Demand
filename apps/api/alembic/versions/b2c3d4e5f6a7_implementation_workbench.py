"""implementation workbench and repairs

Revision ID: b2c3d4e5f6a7
Revises: a1b2c3d4e5f6
Create Date: 2026-06-19 20:00:00.000000
"""

from alembic import op
import sqlalchemy as sa


revision = "b2c3d4e5f6a7"
down_revision = "a1b2c3d4e5f6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "implementation_runs",
        sa.Column("stage", sa.String(length=40), nullable=False, server_default="queued"),
    )
    op.add_column(
        "implementation_runs",
        sa.Column("repair_attempts", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "implementation_runs",
        sa.Column("max_repairs", sa.Integer(), nullable=False, server_default="3"),
    )
    op.add_column(
        "implementation_runs",
        sa.Column("cumulative_repairs", sa.JSON(), nullable=False, server_default="[]"),
    )
    op.add_column(
        "implementation_runs",
        sa.Column("last_failure", sa.JSON(), nullable=True),
    )
    op.create_table(
        "implementation_repair_rounds",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("implementation_id", sa.String(), nullable=False),
        sa.Column("round_number", sa.Integer(), nullable=False),
        sa.Column("diagnosis", sa.Text(), nullable=False),
        sa.Column("plan", sa.JSON(), nullable=False),
        sa.Column("failure", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=40), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["implementation_id"], ["implementation_runs.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "implementation_command_approvals",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("implementation_id", sa.String(), nullable=False),
        sa.Column("repair_round_id", sa.String(), nullable=True),
        sa.Column("command", sa.Text(), nullable=False),
        sa.Column("command_hash", sa.String(length=100), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("impact", sa.Text(), nullable=False),
        sa.Column("risk", sa.String(length=40), nullable=False),
        sa.Column("status", sa.String(length=40), nullable=False),
        sa.Column("execution_output", sa.Text(), nullable=False),
        sa.Column("exit_code", sa.Integer(), nullable=True),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["implementation_id"], ["implementation_runs.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["repair_round_id"],
            ["implementation_repair_rounds.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("implementation_command_approvals")
    op.drop_table("implementation_repair_rounds")
    for name in (
        "last_failure",
        "cumulative_repairs",
        "max_repairs",
        "repair_attempts",
        "stage",
    ):
        op.drop_column("implementation_runs", name)
