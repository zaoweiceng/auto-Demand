import asyncio
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app
from app.models import (
    DesignScope,
    DesignStatus,
    ImplementationRun,
    Job,
    JobStatus,
    Project,
    ProjectActionRun,
)
from app.schemas import ProjectActionPlan
from app.services.project_actions import (
    complete_upgraded_implementation,
    execute_project_action,
)
from app.services.workspace import git_status, run_git


def prepare_repository(root: Path) -> None:
    run_git(root, "init")
    run_git(root, "config", "user.name", "AutoDemand Test")
    run_git(root, "config", "user.email", "test@autodemand.local")
    (root / ".gitignore").write_text(".autodemand-runtime/\n")
    run_git(root, "add", "--all")
    run_git(root, "commit", "-m", "initial")


def test_project_action_catalog_uses_generate_or_update(db, tmp_path: Path):
    prepare_repository(tmp_path)
    project = Project(
        name="Catalog",
        slug="catalog",
        goal="Test project actions",
        path=str(tmp_path),
        kind="existing",
    )
    db.add(project)
    db.commit()

    with TestClient(app) as client:
        response = client.get(f"/api/v1/projects/{project.id}/actions/catalog")
        assert response.status_code == 200
        catalog = {item["action_type"]: item for item in response.json()}
        assert catalog["readme"]["button_label"] == "生成README 文档"
        assert catalog["documentation"]["button_label"] == "生成项目文档"

        (tmp_path / "README.md").write_text("# Existing\n")
        (tmp_path / "doc").mkdir()
        response = client.get(f"/api/v1/projects/{project.id}/actions/catalog")
        catalog = {item["action_type"]: item for item in response.json()}
        assert catalog["readme"]["button_label"] == "更新README 文档"
        assert catalog["documentation"]["button_label"] == "更新项目文档"


def test_project_action_preview_does_not_write_until_approved(
    monkeypatch, db, tmp_path: Path
):
    prepare_repository(tmp_path)
    project = Project(
        name="Preview",
        slug="preview",
        goal="Preview safely",
        path=str(tmp_path),
        kind="existing",
    )
    db.add(project)
    db.commit()

    async def fake_plan(*args, **kwargs):
        return ProjectActionPlan(
            title="更新 README",
            summary="重建项目说明",
            files=[
                {
                    "path": "README.md",
                    "action": "create",
                    "content": "# Preview\n",
                }
            ],
            commands=[],
            impact_analysis={"documentation_only": True, "affected": []},
        )

    monkeypatch.setattr(
        "app.routers.project_actions.generate_project_action_plan", fake_plan
    )
    with TestClient(app) as client:
        response = client.post(
            f"/api/v1/projects/{project.id}/actions/preview",
            json={"action_type": "readme", "instruction": ""},
        )
        assert response.status_code == 200, response.text
        assert not (tmp_path / "README.md").exists()
        assert response.json()["stage"] == "draft"


def test_project_action_executes_in_worktree_and_marks_impacted_scope(
    db, tmp_path: Path
):
    prepare_repository(tmp_path)
    project = Project(
        name="Execute",
        slug="execute",
        goal="Execute safely",
        path=str(tmp_path),
        kind="existing",
    )
    db.add(project)
    db.flush()
    scope = DesignScope(
        project_id=project.id,
        name="API",
        status=DesignStatus.implemented,
        implementation_status="up_to_date",
    )
    db.add(scope)
    db.flush()
    job = Job(
        project_id=project.id,
        kind="project_action",
        status=JobStatus.queued,
        message="queued",
    )
    db.add(job)
    db.flush()
    run = ProjectActionRun(
        project_id=project.id,
        job_id=job.id,
        action_type="custom",
        instruction="update config",
        status=JobStatus.queued,
        stage="queued",
        plan=ProjectActionPlan(
            title="更新项目配置",
            summary="跨模块项目级维护",
            files=[
                {
                    "path": "project.conf",
                    "action": "create",
                    "content": "enabled=true\n",
                }
            ],
            commands=["test -f project.conf"],
            impact_analysis={
                "documentation_only": False,
                "affected": [{"scope_id": scope.id, "reason": "配置变化"}],
            },
        ).model_dump(),
    )
    db.add(run)
    db.commit()

    asyncio.run(execute_project_action(run.id))
    db.refresh(run)
    db.refresh(scope)

    assert run.status == JobStatus.completed
    assert run.commit_sha
    assert (tmp_path / "project.conf").read_text() == "enabled=true\n"
    assert scope.implementation_status == "changes_pending"
    assert scope.status == DesignStatus.awaiting_approval
    assert git_status(tmp_path)["dirty"] is False


def test_completed_upgrade_releases_original_implementation(db, tmp_path: Path):
    project = Project(
        name="Upgrade",
        slug="upgrade",
        goal="Release dependencies",
        path=str(tmp_path),
        kind="existing",
    )
    db.add(project)
    db.flush()
    scope = DesignScope(
        project_id=project.id,
        name="Handler",
        status=DesignStatus.approved,
    )
    db.add(scope)
    db.flush()
    original_job = Job(
        project_id=project.id,
        kind="implementation",
        status=JobStatus.interrupted,
        result={},
    )
    db.add(original_job)
    db.flush()
    original = ImplementationRun(
        project_id=project.id,
        scope_id=scope.id,
        job_id=original_job.id,
        status=JobStatus.interrupted,
        stage="waiting_project_action",
        plan={"summary": "old", "files": [], "commands": [], "tests": []},
        summary="old",
    )
    db.add(original)
    db.flush()
    project_job = Job(
        project_id=project.id,
        kind="project_action",
        status=JobStatus.running,
        result={
            "project_action_id": "action-id",
            "upgraded_from_implementation_id": original.id,
        },
    )
    db.add(project_job)
    db.commit()

    complete_upgraded_implementation(
        db,
        project_job,
        "commit-sha",
        "autodemand/upgrade",
    )
    db.commit()

    assert original.status == JobStatus.completed
    assert original_job.status == JobStatus.completed
    assert scope.status == DesignStatus.implemented
