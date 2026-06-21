"""replace shared resources and add project change sets

Revision ID: f2a3b4c5d6e7
Revises: e1f2a3b4c5d6
"""

from collections.abc import Sequence
import hashlib
import json

import sqlalchemy as sa
from alembic import op

revision: str = "f2a3b4c5d6e7"
down_revision: str | None = "e1f2a3b4c5d6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _stable_key(category: str, name: str, instructions: dict) -> str:
    field = "location" if category.startswith("external_") else "signature"
    identity = "\x1f".join(
        [
            category.strip().casefold(),
            name.strip().casefold(),
            str(instructions.get(field, "")).strip().casefold(),
        ]
    )
    return f"capability:{category.strip().casefold() or 'other'}:{hashlib.sha256(identity.encode()).hexdigest()[:32]}"


def _json_dict(value) -> dict:
    if isinstance(value, dict):
        return dict(value)
    if isinstance(value, str) and value:
        parsed = json.loads(value)
        return dict(parsed) if isinstance(parsed, dict) else {}
    return {}


def upgrade() -> None:
    op.create_table(
        "shared_capabilities",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("project_id", sa.String(), nullable=False),
        sa.Column("stable_key", sa.String(length=300), nullable=False),
        sa.Column("category", sa.String(length=50), nullable=False),
        sa.Column("name", sa.String(length=250), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False, server_default=""),
        sa.Column("provider", sa.String(length=250), nullable=False, server_default=""),
        sa.Column("source", sa.String(length=50), nullable=False, server_default="manual"),
        sa.Column("status", sa.String(length=30), nullable=False, server_default="ready"),
        sa.Column(
            "implementation_status",
            sa.String(length=30),
            nullable=False,
            server_default="planned",
        ),
        sa.Column("instructions", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.UniqueConstraint(
            "project_id",
            "stable_key",
            name="uq_shared_capability_key",
        ),
    )
    connection = op.get_bind()
    rows = list(
        connection.execute(sa.text("SELECT * FROM shared_resources")).mappings()
    )
    grouped: dict[tuple[str, str, str], list] = {}
    for row in rows:
        details = _json_dict(row["details"])
        identity_field = (
            str(details.get("location", ""))
            if str(row["category"]).startswith("external_")
            else str(row["signature"] or "")
        )
        identity = (
            str(row["project_id"]),
            str(row["category"]).strip().casefold(),
            f"{str(row['name']).strip().casefold()}\x1f{identity_field.strip().casefold()}",
        )
        grouped.setdefault(identity, []).append(row)
    source_priority = {"manual": 3, "repository": 2, "design": 1}
    for group in grouped.values():
        row = max(
            group,
            key=lambda item: (
                source_priority.get(str(item["source"]), 0),
                item["implementation_status"] == "implemented",
                len(str(item["description"] or "")),
            ),
        )
        details = _json_dict(row["details"])
        instructions = {
            "signature": row["signature"] or "",
            "location": details.pop("location", ""),
            "authentication": details.pop("authentication", ""),
            "credential_ref": details.pop("credential_ref", ""),
            "call_instructions": details.pop("call_instructions", ""),
            "input_example": details.pop("input_example", None),
            "output_schema": details.pop("output_schema", None),
            "extras": details,
        }
        external = str(row["category"]).startswith("external_")
        status = (
            "needs_review"
            if external
            and (
                not str(instructions["location"]).strip()
                or not str(instructions["call_instructions"]).strip()
            )
            else "ready"
        )
        connection.execute(
            sa.text(
                """
                INSERT INTO shared_capabilities
                (id, project_id, stable_key, category, name, summary, provider,
                 source, status, implementation_status, instructions, created_at, updated_at)
                VALUES
                (:id, :project_id, :stable_key, :category, :name, :summary, :provider,
                 :source, :status, :implementation_status, :instructions, :created_at, :updated_at)
                """
            ),
            {
                "id": row["id"],
                "project_id": row["project_id"],
                "stable_key": _stable_key(row["category"], row["name"], instructions),
                "category": row["category"],
                "name": row["name"],
                "summary": row["description"] or "",
                "provider": row["provider"] or "",
                "source": row["source"] or "manual",
                "status": status,
                "implementation_status": (
                    "implemented"
                    if any(
                        item["implementation_status"] == "implemented"
                        for item in group
                    )
                    else "planned"
                ),
                "instructions": json.dumps(instructions, ensure_ascii=False),
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            },
        )
    op.drop_table("shared_resources")

    op.create_table(
        "capability_candidates",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("project_id", sa.String(), nullable=False),
        sa.Column("action_request_id", sa.String(), nullable=True),
        sa.Column("category", sa.String(length=50), nullable=False),
        sa.Column("name", sa.String(length=250), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False, server_default=""),
        sa.Column("provider", sa.String(length=250), nullable=False, server_default=""),
        sa.Column("instructions", sa.JSON(), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False, server_default=""),
        sa.Column("status", sa.String(length=30), nullable=False, server_default="pending"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["action_request_id"], ["action_requests.id"], ondelete="SET NULL"
        ),
    )
    op.create_table(
        "project_change_sets",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("project_id", sa.String(), nullable=False),
        sa.Column("parent_id", sa.String(), nullable=True),
        sa.Column("source", sa.String(length=40), nullable=False, server_default="manual"),
        sa.Column("instruction", sa.Text(), nullable=False, server_default=""),
        sa.Column("summary", sa.Text(), nullable=False, server_default=""),
        sa.Column("status", sa.String(length=30), nullable=False, server_default="draft"),
        sa.Column("impact_analysis", sa.JSON(), nullable=False),
        sa.Column("design_snapshot", sa.JSON(), nullable=False),
        sa.Column("implementation_plan", sa.JSON(), nullable=True),
        sa.Column(
            "implementation_plan_revision",
            sa.Integer(),
            nullable=False,
            server_default="0",
        ),
        sa.Column("current_plan_revision_id", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["parent_id"], ["project_change_sets.id"], ondelete="SET NULL"
        ),
    )
    with op.batch_alter_table("projects") as batch:
        batch.add_column(sa.Column("current_change_set_id", sa.String(), nullable=True))
        batch.create_foreign_key(
            "fk_projects_current_change_set",
            "project_change_sets",
            ["current_change_set_id"],
            ["id"],
            ondelete="SET NULL",
        )
    with op.batch_alter_table("design_revisions") as batch:
        batch.add_column(sa.Column("change_set_id", sa.String(), nullable=True))
        batch.create_foreign_key(
            "fk_design_revisions_change_set",
            "project_change_sets",
            ["change_set_id"],
            ["id"],
            ondelete="SET NULL",
        )
    with op.batch_alter_table("implementation_batches") as batch:
        batch.add_column(sa.Column("change_set_id", sa.String(), nullable=True))
        batch.create_foreign_key(
            "fk_implementation_batches_change_set",
            "project_change_sets",
            ["change_set_id"],
            ["id"],
            ondelete="SET NULL",
        )
    op.create_table(
        "change_set_plan_revisions",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("change_set_id", sa.String(), nullable=False),
        sa.Column("parent_id", sa.String(), nullable=True),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("instruction", sa.Text(), nullable=False, server_default=""),
        sa.Column("plan", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["change_set_id"], ["project_change_sets.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["parent_id"], ["change_set_plan_revisions.id"], ondelete="SET NULL"
        ),
    )
    with op.batch_alter_table("project_change_sets") as batch:
        batch.create_foreign_key(
            "fk_project_change_sets_current_plan_revision",
            "change_set_plan_revisions",
            ["current_plan_revision_id"],
            ["id"],
            ondelete="SET NULL",
        )


def downgrade() -> None:
    raise RuntimeError("This destructive capability migration does not support downgrade")
