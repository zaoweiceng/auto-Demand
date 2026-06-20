"""backfill legacy implementation state

Revision ID: e5f6a7b8c9d0
Revises: d4e5f6a7b8c9
Create Date: 2026-06-19 23:10:00.000000
"""

import json
import uuid
from datetime import UTC, datetime

from alembic import op
import sqlalchemy as sa


revision = "e5f6a7b8c9d0"
down_revision = "d4e5f6a7b8c9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        sa.text(
            """
            UPDATE design_scopes
            SET implementation_status = 'up_to_date',
                implemented_revision = revision
            WHERE status = 'implemented'
              AND (
                implementation_status = 'not_started'
                OR implemented_revision IS NULL
              )
            """
        )
    )
    connection = op.get_bind()
    legacy_runs = connection.execute(
        sa.text(
            """
            SELECT
                implementation_runs.id AS run_id,
                implementation_runs.project_id,
                implementation_runs.scope_id,
                implementation_runs.job_id,
                implementation_runs.status,
                implementation_runs.created_at,
                implementation_runs.updated_at,
                design_scopes.parent_scope_id,
                design_scopes.name,
                design_scopes.revision
            FROM implementation_runs
            JOIN design_scopes
              ON design_scopes.id = implementation_runs.scope_id
            WHERE implementation_runs.batch_id IS NULL
            """
        )
    ).mappings().all()
    for row in legacy_runs:
        batch_id = str(uuid.uuid4())
        status = {
            "completed": "completed",
            "running": "running",
            "failed": "blocked",
            "interrupted": "blocked",
            "cancelled": "blocked",
        }.get(
            row["status"],
            "queued"
            if row["status"] == "queued" and row["job_id"]
            else "draft",
        )
        created_at = row["created_at"] or datetime.now(UTC)
        updated_at = row["updated_at"] or created_at
        connection.execute(
            sa.text(
                """
                INSERT INTO implementation_batches (
                    id, project_id, root_scope_id, status,
                    design_snapshot, impact_analysis, created_at, updated_at
                ) VALUES (
                    :id, :project_id, :root_scope_id, :status,
                    :design_snapshot, :impact_analysis, :created_at, :updated_at
                )
                """
            ),
            {
                "id": batch_id,
                "project_id": row["project_id"],
                "root_scope_id": row["scope_id"],
                "status": status,
                "design_snapshot": json.dumps(
                    {
                        "scopes": [
                            {
                                "scope_id": row["scope_id"],
                                "parent_scope_id": row["parent_scope_id"],
                                "name": row["name"],
                                "revision": row["revision"],
                            }
                        ]
                    },
                    ensure_ascii=False,
                ),
                "impact_analysis": json.dumps(
                    {
                        "summary": "由旧版单层实现记录迁移",
                        "affected": [
                            {
                                "scope_id": row["scope_id"],
                                "reason": "历史实现记录",
                            }
                        ],
                    },
                    ensure_ascii=False,
                ),
                "created_at": created_at,
                "updated_at": updated_at,
            },
        )
        connection.execute(
            sa.text(
                """
                UPDATE implementation_runs
                SET batch_id = :batch_id,
                    design_revision = :revision,
                    plan_type = CASE
                        WHEN :status = 'completed' THEN 'incremental'
                        ELSE plan_type
                    END
                WHERE id = :run_id
                """
            ),
            {
                "batch_id": batch_id,
                "revision": row["revision"],
                "status": row["status"],
                "run_id": row["run_id"],
            },
        )
    op.execute(
        sa.text(
            """
            UPDATE design_scopes
            SET implementation_status = 'running'
            WHERE status = 'implementing'
              AND implementation_status = 'not_started'
            """
        )
    )


def downgrade() -> None:
    pass
