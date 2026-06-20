from pathlib import Path

from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

from alembic import command
from app.config import get_settings


def alembic_config() -> Config:
    path = Path(__file__).parents[1] / "alembic.ini"
    return Config(str(path))


def test_queue_migration_recovers_partially_upgraded_database(monkeypatch, tmp_path: Path):
    database = tmp_path / "legacy.db"
    monkeypatch.setenv("AUTODEMAND_DATABASE_URL", f"sqlite:///{database}")
    monkeypatch.setenv("AUTODEMAND_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    try:
        command.upgrade(alembic_config(), "4904a16492cd")
        engine = create_engine(f"sqlite:///{database}")
        with engine.begin() as connection:
            connection.execute(
                text(
                    "ALTER TABLE implementation_runs "
                    "ADD COLUMN priority INTEGER DEFAULT 0 NOT NULL"
                )
            )
            connection.execute(
                text(
                    "ALTER TABLE implementation_runs "
                    "ADD COLUMN attempts INTEGER DEFAULT 0 NOT NULL"
                )
            )
            connection.execute(
                text(
                    "ALTER TABLE implementation_runs "
                    "ADD COLUMN max_attempts INTEGER DEFAULT 3 NOT NULL"
                )
            )
        command.upgrade(alembic_config(), "head")

        inspector = inspect(engine)
        columns = {
            column["name"] for column in inspector.get_columns("implementation_runs")
        }
        assert {
            "priority",
            "attempts",
            "max_attempts",
            "stage",
            "repair_attempts",
            "max_repairs",
            "cumulative_repairs",
            "last_failure",
            "solution_options",
            "selected_solution",
            "batch_id",
            "design_revision",
            "base_commit_sha",
            "plan_type",
            "auto_command_review",
            "planned_commit_sha",
            "contract_fingerprint",
            "plan_fingerprint",
            "contract_repair_attempts",
        } <= columns
        assert "technology_routes" in inspector.get_table_names()
        assert "repository_analysis_runs" in inspector.get_table_names()
        assert "project_initialization_runs" in inspector.get_table_names()
        assert "implementation_repair_rounds" in inspector.get_table_names()
        assert "implementation_command_approvals" in inspector.get_table_names()
        approval_columns = {
            column["name"]
            for column in inspector.get_columns(
                "implementation_command_approvals"
            )
        }
        assert {"auto_review", "auto_reviewed_at"} <= approval_columns
        assert "implementation_batches" in inspector.get_table_names()
        assert "implementation_dependencies" in inspector.get_table_names()
        assert "project_action_runs" in inspector.get_table_names()
        assert "project_action_command_runs" in inspector.get_table_names()
        assert "project_action_command_approvals" in inspector.get_table_names()
        assert "project_contract_revisions" in inspector.get_table_names()
        batch_columns = {
            column["name"]
            for column in inspector.get_columns("implementation_batches")
        }
        assert "contract_fingerprint" in batch_columns
        assert {
            "source_commit_sha",
            "contract_fingerprint",
            "plan_fingerprint",
        } <= approval_columns
        scope_columns = {
            column["name"] for column in inspector.get_columns("design_scopes")
        }
        assert {"implementation_status", "implemented_revision"} <= scope_columns
        with engine.connect() as connection:
            version = connection.scalar(text("SELECT version_num FROM alembic_version"))
        assert version == "c9d0e1f2a3b4"
    finally:
        get_settings.cache_clear()


def test_legacy_completed_implementation_is_migrated_to_batch(
    monkeypatch,
    tmp_path: Path,
):
    database = tmp_path / "legacy-implementation.db"
    monkeypatch.setenv("AUTODEMAND_DATABASE_URL", f"sqlite:///{database}")
    monkeypatch.setenv("AUTODEMAND_DATA_DIR", str(tmp_path / "data"))
    get_settings.cache_clear()
    try:
        command.upgrade(alembic_config(), "d4e5f6a7b8c9")
        engine = create_engine(f"sqlite:///{database}")
        with engine.begin() as connection:
            timestamp = "2026-06-19 12:00:00"
            connection.execute(
                text(
                    """
                    INSERT INTO projects (
                        id, name, slug, goal, description, path, kind,
                        share_repository_context, git_branch, scan_summary,
                        created_at, updated_at
                    ) VALUES (
                        'project', 'Legacy', 'legacy', 'goal', '', '/tmp/legacy',
                        'existing', 0, NULL, NULL, :timestamp, :timestamp
                    )
                    """
                ),
                {"timestamp": timestamp},
            )
            connection.execute(
                text(
                    """
                    INSERT INTO design_scopes (
                        id, project_id, parent_scope_id, source_node_id, name,
                        depth, status, revision, viewport,
                        implementation_status, implemented_revision,
                        created_at, updated_at
                    ) VALUES (
                        'scope', 'project', NULL, NULL, 'Legacy Scope', 0,
                        'implemented', 4, NULL, 'not_started', NULL,
                        :timestamp, :timestamp
                    )
                    """
                ),
                {"timestamp": timestamp},
            )
            connection.execute(
                text(
                    """
                    INSERT INTO implementation_runs (
                        id, project_id, scope_id, job_id, status, priority,
                        attempts, max_attempts, plan, summary, stage,
                        repair_attempts, max_repairs, cumulative_repairs,
                        last_failure, solution_options, selected_solution,
                        batch_id, design_revision, base_commit_sha, plan_type,
                        created_at, updated_at
                    ) VALUES (
                        'run', 'project', 'scope', NULL, 'completed', 0, 1, 3,
                        '{"summary":"legacy","files":[],"commands":[],"tests":[]}',
                        'legacy', 'completed', 0, 3, '[]', NULL, '[]', NULL,
                        NULL, 1, NULL, 'full', :timestamp, :timestamp
                    )
                    """
                ),
                {"timestamp": timestamp},
            )
        command.upgrade(alembic_config(), "head")

        with engine.connect() as connection:
            scope = connection.execute(
                text(
                    "SELECT implementation_status, implemented_revision "
                    "FROM design_scopes WHERE id = 'scope'"
                )
            ).one()
            run = connection.execute(
                text(
                    "SELECT batch_id, design_revision "
                    "FROM implementation_runs WHERE id = 'run'"
                )
            ).one()
            batch = connection.execute(
                text(
                    "SELECT status FROM implementation_batches "
                    "WHERE id = :batch_id"
                ),
                {"batch_id": run.batch_id},
            ).one()

        assert scope.implementation_status == "up_to_date"
        assert scope.implemented_revision == 4
        assert run.batch_id
        assert run.design_revision == 4
        assert batch.status == "completed"
    finally:
        get_settings.cache_clear()
