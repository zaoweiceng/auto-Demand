import asyncio
from pathlib import Path

from fastapi.testclient import TestClient

from app.db import SessionLocal
from app.main import app
from app.models import (
    DesignNode,
    DesignScope,
    DesignStatus,
    ImplementationRun,
    Job,
    JobStatus,
    Project,
    RuntimeSession,
    StartupConfig,
)
from app.routers.designs import child_generation_locks, generate_child_scope
from app.routers.runtime import run_runtime
from app.schemas import GenerateScopeRequest
from app.services.implementation import _execute, execute_implementation
from app.services.workspace import run_git


def test_project_creation_and_listing(tmp_path: Path):
    target = tmp_path / "generated-project"
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/projects",
            json={
                "name": "Generated Project",
                "goal": "Validate the local project workflow",
                "description": "A test project",
                "path": str(target),
                "kind": "new",
            },
        )
        assert response.status_code == 200, response.text
        project = response.json()
        assert project["slug"] == "generated-project"
        assert target.is_dir()
        assert (target / ".git").is_dir()

        projects = client.get("/api/v1/projects")
        assert projects.status_code == 200
        assert [item["id"] for item in projects.json()] == [project["id"]]


def test_health_and_settings_are_local():
    with TestClient(app) as client:
        assert client.get("/api/health").json() == {"status": "ok"}
        settings = client.get("/api/v1/settings")
        assert settings.status_code == 200
        payload = settings.json()
        assert payload["data_dir"]
        assert payload["default_projects_root"]


def test_project_technology_shared_catalog_and_startup_detection(tmp_path: Path):
    target = tmp_path / "workspace-project"
    target.mkdir()
    (target / "package.json").write_text(
        '{"scripts":{"dev":"vite"},"dependencies":{"vite":"latest"}}'
    )
    (target / "shared.ts").write_text(
        "export interface User { id: string }\n"
        "export function loadUser(id: string) { return id }\n"
    )
    run_git(target, "init")
    with TestClient(app) as client:
        project = client.post(
            "/api/v1/projects",
            json={
                "name": "Workspace Project",
                "goal": "Exercise workspace features",
                "path": str(target),
                "kind": "existing",
            },
        ).json()
        project_id = project["id"]

        technology = client.get(f"/api/v1/projects/{project_id}/technology")
        assert technology.status_code == 200, technology.text
        assert technology.json()["status"] == "draft"
        saved = client.put(
            f"/api/v1/projects/{project_id}/technology",
            json={
                "content": {
                    "summary": "Web application",
                    "items": [
                        {
                            "category": "language",
                            "name": "Language",
                            "choice": "TypeScript",
                            "purpose": "Shared contracts",
                        }
                    ],
                }
            },
        )
        assert saved.status_code == 200, saved.text
        approved = client.post(
            f"/api/v1/projects/{project_id}/technology/approve"
        )
        assert approved.json()["status"] == "approved"

        shared = client.get(f"/api/v1/projects/{project_id}/shared")
        assert shared.status_code == 200, shared.text
        assert {item["name"] for item in shared.json()} >= {"User", "loadUser"}

        configs = client.get(f"/api/v1/projects/{project_id}/startup-configs")
        assert configs.status_code == 200, configs.text
        assert configs.json()[0]["command"] == "pnpm dev"


def test_runtime_session_captures_process_output(db, tmp_path: Path):
    project = Project(
        name="Runtime Project",
        slug="runtime-project",
        goal="Run a local process",
        path=str(tmp_path),
    )
    db.add(project)
    db.flush()
    config = StartupConfig(
        project_id=project.id,
        name="Smoke",
        command="python -c \"print('runtime-ready')\"",
        working_directory=".",
        service_type="service",
    )
    db.add(config)
    db.flush()
    session = RuntimeSession(
        project_id=project.id,
        config_id=config.id,
        status=JobStatus.queued,
    )
    db.add(session)
    db.commit()

    asyncio.run(run_runtime(session.id))
    db.refresh(session)

    assert session.status == JobStatus.completed
    assert session.exit_code == 0
    assert "runtime-ready" in session.log_text


def test_operation_log_is_listed_with_jobs(tmp_path: Path):
    target = tmp_path / "logged-project"
    with TestClient(app) as client:
        project = client.post(
            "/api/v1/projects",
            json={
                "name": "Logged Project",
                "goal": "Track operations",
                "path": str(target),
                "kind": "new",
            },
        ).json()
        response = client.post(
            "/api/v1/jobs/log",
            json={
                "project_id": project["id"],
                "kind": "operation",
                "message": "画布设计已保存",
            },
        )
        assert response.status_code == 200, response.text
        logged = response.json()
        assert logged["status"] == "completed"
        assert logged["progress"] == 100

        jobs = client.get(f"/api/v1/jobs?project_id={project['id']}")
        assert jobs.status_code == 200
        assert jobs.json()[0]["message"] == "画布设计已保存"


def test_approve_implementation_starts_background_task(monkeypatch, tmp_path: Path):
    launched: list[str] = []

    async def noop(run_id: str) -> None:
        launched.append(run_id)

    def fake_launch(run_id: str) -> None:
        asyncio.create_task(noop(run_id))

    monkeypatch.setattr("app.routers.implementations.launch", fake_launch)
    with SessionLocal() as db:
        project = Project(
            name="Implementation Project",
            slug="implementation-project",
            goal="Approve generated code",
            path=str(tmp_path),
        )
        db.add(project)
        db.flush()
        scope = DesignScope(
            project_id=project.id,
            name="组件",
            status=DesignStatus.approved,
        )
        db.add(scope)
        db.flush()
        run = ImplementationRun(
            project_id=project.id,
            scope_id=scope.id,
            status=JobStatus.queued,
            plan={"summary": "noop", "files": [], "commands": [], "tests": []},
            summary="noop",
        )
        db.add(run)
        db.commit()
        run_id = run.id

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/implementations/approve",
            json={"run_id": run_id},
        )

    assert response.status_code == 200, response.text
    assert response.json()["id"] == run_id
    assert launched == [run_id]


def test_concurrent_child_generation_reuses_existing_scope(monkeypatch, tmp_path: Path):
    child_generation_locks.clear()
    calls = 0

    async def fake_generate_scope(db, project, parent, source_node):
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.01)
        child = DesignScope(
            project_id=project.id,
            parent_scope_id=parent.id,
            source_node_id=source_node.id,
            name=source_node.label,
            depth=parent.depth + 1,
            status=DesignStatus.awaiting_approval,
        )
        db.add(child)
        db.commit()
        db.refresh(child)
        return child

    monkeypatch.setattr("app.routers.designs.generate_scope", fake_generate_scope)
    with SessionLocal() as db:
        project = Project(
            name="Design Project",
            slug="design-project",
            goal="Generate one child",
            path=str(tmp_path),
        )
        db.add(project)
        db.flush()
        parent = DesignScope(
            project_id=project.id,
            name="父级",
            status=DesignStatus.approved,
        )
        db.add(parent)
        db.flush()
        node = DesignNode(
            scope_id=parent.id,
            node_key="file_service",
            kind="service",
            label="文件系统服务",
            description="",
            details={},
            position={"x": 0, "y": 0},
            has_children=True,
        )
        parent.nodes.append(node)
        db.commit()
        parent_id = parent.id

    async def request_child() -> str:
        with SessionLocal() as db:
            scope = await generate_child_scope(
                parent_id,
                GenerateScopeRequest(source_node_key="file_service"),
                db,
            )
            return scope.id

    async def run_requests() -> tuple[str, str]:
        first, second = await asyncio.gather(request_child(), request_child())
        return first, second

    first_id, second_id = asyncio.run(run_requests())

    assert first_id == second_id
    assert calls == 1


def test_implementation_queue_can_be_prioritized_and_completed_manually(tmp_path: Path):
    with SessionLocal() as db:
        project = Project(
            name="Queue Project",
            slug="queue-project",
            goal="Manage queue",
            path=str(tmp_path),
        )
        db.add(project)
        db.flush()
        scope = DesignScope(
            project_id=project.id,
            name="组件",
            status=DesignStatus.approved,
        )
        db.add(scope)
        db.flush()
        job = Job(
            project_id=project.id,
            kind="implementation",
            status=JobStatus.failed,
            progress=45,
            message="组件实现失败",
            error="网络错误",
            result={
                "scope_id": scope.id,
                "failed_command": "pnpm install",
                "command_output": "registry timeout",
            },
        )
        db.add(job)
        db.flush()
        run = ImplementationRun(
            project_id=project.id,
            scope_id=scope.id,
            job_id=job.id,
            status=JobStatus.failed,
            priority=1,
            attempts=1,
            max_attempts=3,
            plan={"summary": "noop", "files": [], "commands": [], "tests": []},
            summary="noop",
        )
        db.add(run)
        db.flush()
        job.result = job.result | {"run_id": run.id}
        db.commit()
        project_id = project.id
        run_id = run.id
        job_id = job.id
        scope_id = scope.id

    with TestClient(app) as client:
        listed = client.get(f"/api/v1/implementations/queue?project_id={project_id}")
        assert listed.status_code == 200, listed.text
        assert listed.json()[0]["id"] == run_id

        updated = client.patch(
            f"/api/v1/implementations/{run_id}/queue",
            json={"priority": 9, "max_attempts": 5},
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["priority"] == 9
        assert updated.json()["max_attempts"] == 5

        completed = client.post(f"/api/v1/implementations/{run_id}/complete")
        assert completed.status_code == 200, completed.text
        assert completed.json()["status"] == "completed"

    with SessionLocal() as db:
        scope = db.get(DesignScope, scope_id)
        job = db.get(Job, job_id)
        assert scope.status == DesignStatus.implemented
        assert job.status == JobStatus.completed
        assert job.result["manual_completion"] is True


def test_failed_validation_records_command_details(db, tmp_path: Path):
    project = Project(
        name="Validation Project",
        slug="validation-project",
        goal="Record failed command",
        path=str(tmp_path),
    )
    db.add(project)
    db.flush()
    scope = DesignScope(
        project_id=project.id,
        name="组件",
        status=DesignStatus.approved,
    )
    db.add(scope)
    db.flush()
    run = ImplementationRun(
        project_id=project.id,
        scope_id=scope.id,
        status=JobStatus.running,
        plan={
            "summary": "validation",
            "files": [
                {"path": "src/app.js", "action": "create", "content": "console.log('ok')"}
            ],
            "commands": ["test -f missing.txt"],
            "tests": [],
        },
        summary="validation",
    )
    job = Job(
        project_id=project.id,
        kind="implementation",
        status=JobStatus.running,
        progress=5,
        message="正在准备项目工作区",
    )
    db.add(run)
    db.add(job)
    db.commit()

    try:
        asyncio.run(_execute(db, project, scope, run, job))
    except RuntimeError:
        pass
    else:
        raise AssertionError("validation should fail")

    assert job.result["failed_command"] == "test -f missing.txt"
    assert job.result["exit_code"] == 1
    assert job.result["failed_command_index"] == 0


def test_dirty_git_workspace_does_not_lock_design(db, tmp_path: Path):
    run_git(tmp_path, "init")
    (tmp_path / "manual-change.txt").write_text("manual")
    project = Project(
        name="Dirty Project",
        slug="dirty-project",
        goal="Keep design editable",
        path=str(tmp_path),
    )
    db.add(project)
    db.flush()
    scope = DesignScope(
        project_id=project.id,
        name="组件",
        status=DesignStatus.approved,
    )
    db.add(scope)
    db.flush()
    run = ImplementationRun(
        project_id=project.id,
        scope_id=scope.id,
        status=JobStatus.queued,
        plan={"summary": "noop", "files": [], "commands": [], "tests": []},
        summary="noop",
    )
    db.add(run)
    db.commit()

    asyncio.run(execute_implementation(run.id))
    db.refresh(run)
    db.refresh(scope)
    job = db.get(Job, run.job_id)

    assert run.status == JobStatus.failed
    assert scope.status == DesignStatus.approved
    assert job
    assert job.result["failed_command"] == "git status --porcelain"
    assert "manual-change.txt" in job.result["command_output"]
