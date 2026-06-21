import asyncio
from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app
from app.models import ActionRequest, DesignScope, ImplementationRun, Job, JobStatus, Project
from app.services.action_requests import recover_action_requests


def action_fixture(db, tmp_path: Path):
    project = Project(
        name="Persistent actions",
        slug="persistent-actions",
        goal="Keep button actions reliable",
        path=str(tmp_path),
        kind="existing",
    )
    db.add(project)
    db.flush()
    scope = DesignScope(project_id=project.id, name="API")
    db.add(scope)
    db.flush()
    job = Job(
        project_id=project.id,
        kind="implementation",
        status=JobStatus.interrupted,
        result={},
    )
    db.add(job)
    db.flush()
    run = ImplementationRun(
        project_id=project.id,
        scope_id=scope.id,
        job_id=job.id,
        status=JobStatus.interrupted,
        stage="waiting_solution",
        summary="Retry within boundary",
        plan={"summary": "old", "files": [], "commands": [], "tests": []},
        solution_options=[
            {
                "id": "scoped",
                "title": "当前边界重试",
                "description": "重新生成当前层级计划",
                "rationale": "限制修改范围",
                "tradeoffs": [],
                "action": "retry_scoped",
                "instruction": "仅修改当前层级",
            }
        ],
    )
    db.add(run)
    db.commit()
    return project, run


def test_solution_selection_is_immediately_persisted_and_idempotent(
    monkeypatch,
    db,
    tmp_path: Path,
):
    project, run = action_fixture(db, tmp_path)
    monkeypatch.setattr(
        "app.routers.implementations.launch_action_request",
        lambda action_id: None,
    )
    headers = {"Idempotency-Key": "same-click"}
    with TestClient(app) as client:
        first = client.post(
            f"/api/v1/implementations/{run.id}/select-repair-solution",
            json={"option_id": "scoped"},
            headers=headers,
        )
        second = client.post(
            f"/api/v1/implementations/{run.id}/select-repair-solution",
            json={"option_id": "scoped"},
            headers=headers,
        )
        listed = client.get(f"/api/v1/projects/{project.id}/action-requests")

    assert first.status_code == 202
    assert second.status_code == 202
    assert first.json()["id"] == second.json()["id"]
    assert len(listed.json()) == 1
    db.refresh(run)
    assert run.stage == "solution_planning"


def test_running_action_is_requeued_after_restart(monkeypatch, db, tmp_path: Path):
    project, run = action_fixture(db, tmp_path)
    action = ActionRequest(
        project_id=project.id,
        action_type="implementation_solution",
        target_type="implementation",
        target_id=run.id,
        idempotency_key="restart",
        payload={"option_id": "scoped"},
        status="running",
        stage="generating_solution_plan",
        progress=35,
        message="running",
    )
    db.add(action)
    db.commit()
    launched: list[str] = []
    monkeypatch.setattr(
        "app.services.action_requests.launch_action_request",
        launched.append,
    )

    recover_action_requests()

    db.refresh(action)
    assert action.status == "queued"
    assert action.stage == "queued"
    assert action.progress == 0
    assert launched == [action.id]


def test_failed_solution_action_restores_choice_state(
    monkeypatch,
    db,
    tmp_path: Path,
):
    project, run = action_fixture(db, tmp_path)
    action = ActionRequest(
        project_id=project.id,
        action_type="implementation_solution",
        target_type="implementation",
        target_id=run.id,
        idempotency_key="failure",
        payload={"option_id": "scoped"},
        status="queued",
        stage="queued",
        message="queued",
    )
    db.add(action)
    run.stage = "solution_planning"
    db.commit()

    async def fail(*args, **kwargs):
        raise RuntimeError("模型暂时不可用")

    monkeypatch.setattr(
        "app.routers.implementations.apply_repair_solution",
        fail,
    )
    from app.services.action_requests import execute_action_request

    asyncio.run(execute_action_request(action.id))

    db.refresh(action)
    db.refresh(run)
    assert action.status == "failed"
    assert action.error["message"] == "模型暂时不可用"
    assert run.stage == "waiting_solution"
    assert run.last_failure["solution_generation_error"]["retryable"] is True
