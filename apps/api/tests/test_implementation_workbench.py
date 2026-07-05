import asyncio
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.events import EventBus
from app.main import app
from app.models import (
    CommandRun,
    DeferredInterface,
    DesignExpansionRun,
    DesignNode,
    DesignScope,
    DesignStatus,
    ImplementationCommandApproval,
    ImplementationBatch,
    ImplementationDependency,
    ImplementationRepairRound,
    ImplementationRun,
    Job,
    JobStatus,
    Project,
    ProjectActionRun,
    SharedCapability,
)
from app.routers.implementations import (
    build_implementation_batch_preview,
    compute_scope_task_readiness,
    next_queued_run_id,
)
from app.schemas import (
    CommandAutoReviewDecision,
    CommandRiskAssessment,
    CommandRiskDecision,
    ImplementationImpactAnalysis,
    ImplementationPlan,
    ImplementationRepairPlan,
    ImplementationSolutionOption,
    ImplementationSolutionOptions,
    ProjectActionPlan,
    RepairCommand,
    TaskBoundaryAssessment,
    TaskBoundaryDecision,
    ValidationContextPathAssessment,
)
from app.services.action_requests import execute_action_request
from app.services.implementation import (
    ApprovalRequired,
    CommandExecutionError,
    TaskBoundaryViolation,
    UserSolutionRequired,
    _execute,
    assess_command_risks,
    auto_review_pending_commands,
    classify_command,
    collect_plan_boundary_issues,
    concise_implementation_title,
    generate_implementation_plan,
    normalize_contract_changes,
    prepare_plan_command_approvals,
    review_and_validate_plan_contract_boundaries,
    run_command,
    validate_plan_contract_boundaries,
)
from app.services.workspace import git_status, run_git


def implementation_fixture(db, tmp_path: Path, *, max_repairs: int = 3):
    project = Project(
        name="Workbench Project",
        slug="workbench-project",
        goal="Exercise implementation recovery",
        path=str(tmp_path),
        kind="existing",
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
        stage="validating",
        max_repairs=max_repairs,
        plan={
            "summary": "Validate repair",
            "files": [],
            "validation": {
                "mode": "component",
                "commands": [{"command": "test -f fixed.txt"}],
            },
        },
        summary="Validate repair",
    )
    db.add(run)
    db.flush()
    job = Job(
        project_id=project.id,
        kind="implementation",
        status=JobStatus.running,
        progress=60,
        message="正在执行完整验证",
        result={"run_id": run.id, "scope_id": scope.id},
    )
    db.add(job)
    db.flush()
    run.job_id = job.id
    db.commit()
    return project, scope, run, job


def disable_preview_background_task(monkeypatch):
    def close_task(coro):
        coro.close()

    monkeypatch.setattr("app.routers.implementations.asyncio.create_task", close_task)


def test_component_validation_does_not_run_unrelated_project_tests(db, tmp_path: Path):
    project, scope, run, job = implementation_fixture(db, tmp_path)
    (tmp_path / "package.json").write_text(
        '{"scripts":{"test":"node -e \\"process.exit(9)\\""}}'
    )
    run_git(tmp_path, "init")
    run_git(tmp_path, "config", "user.name", "AutoDemand Test")
    run_git(tmp_path, "config", "user.email", "test@autodemand.local")
    run_git(tmp_path, "add", "--all")
    run_git(tmp_path, "commit", "-m", "failing unrelated project test")
    run.plan = {
        "summary": "只验证当前组件",
        "files": [
            {
                "path": "src/component.js",
                "action": "create",
                "content": "export const value = 1;\n",
            }
        ],
        "owned_paths": ["src/component.js"],
        "validation": {
            "mode": "component",
            "commands": [
                {
                    "command": "test -f src/component.js",
                    "purpose": "验证当前组件文件",
                    "paths": ["src/component.js"],
                }
            ],
        },
    }
    db.commit()

    asyncio.run(_execute(db, project, scope, run, job))
    db.refresh(run)

    assert run.status == JobStatus.completed
    commands = list(
        db.scalars(
            select(CommandRun.command).where(CommandRun.implementation_id == run.id)
        ).all()
    )
    assert commands == ["test -f src/component.js"]
    assert "npm run test" not in commands
    assert git_status(tmp_path)["dirty"] is False


def test_unimplemented_dependency_creates_deferred_contract_stub(db, tmp_path: Path):
    project, consumer, run, job = implementation_fixture(db, tmp_path)
    provider = DesignScope(
        project_id=project.id,
        name="Provider",
        status=DesignStatus.approved,
    )
    db.add(provider)
    db.flush()
    run.plan = {
        "summary": "通过契约桩实现消费者",
        "files": [
            {
                "path": "contracts/provider.py",
                "action": "create",
                "content": (
                    "class ProviderPort:\n"
                    "    def fetch(self, key: str) -> str:\n"
                    "        raise NotImplementedError('provider not implemented')\n"
                ),
            }
        ],
        "owned_paths": ["contracts"],
        "contract_changes": ["contracts/provider.py"],
        "requires": [
            {
                "interface_id": "provider.fetch",
                "owner_scope_id": provider.id,
                "signature": "fetch(key: str) -> str",
                "status": "stubbed",
                "evidence_paths": ["contracts/provider.py"],
            }
        ],
        "validation": {
            "mode": "component",
            "commands": [
                {
                    "command": "python -m py_compile contracts/provider.py",
                    "purpose": "验证契约桩可编译",
                    "paths": ["contracts/provider.py"],
                    "interface_ids": ["provider.fetch"],
                }
            ],
            "owned_paths": ["contracts"],
            "interface_ids": ["provider.fetch"],
        },
    }
    db.commit()

    asyncio.run(_execute(db, project, consumer, run, job))
    deferred = db.scalar(
        select(DeferredInterface).where(
            DeferredInterface.interface_id == "provider.fetch"
        )
    )

    assert run.status == JobStatus.completed
    assert provider.implemented_revision is None
    assert deferred is not None
    assert deferred.status == "stubbed"
    assert deferred.stub_paths == ["contracts/provider.py"]
    document = (
        tmp_path / "doc" / "ai-interface-contracts.json"
    ).read_text()
    assert '"provider.fetch"' in document
    assert git_status(tmp_path)["dirty"] is False


def test_implementation_title_is_short_and_has_scope_fallback(db, tmp_path: Path):
    _, scope, _, _ = implementation_fixture(db, tmp_path)

    assert (
        concise_implementation_title(
            scope,
            ImplementationPlan(
                title="查询服务",
                summary="完整实现查询服务",
                files=[],
                commands=[],
                tests=[],
            ),
        )
        == "查询服务"
    )
    assert concise_implementation_title(
        scope,
        ImplementationPlan(
            title="这是一个非常长的任务标题" * 5,
            summary="详情",
            files=[],
            commands=[],
            tests=[],
        ),
    ).endswith("…")


def test_recursive_batch_creates_leaf_first_dependencies(
    monkeypatch,
    db,
    tmp_path: Path,
):
    project = Project(
        name="Recursive Batch",
        slug="recursive-batch",
        goal="Implement a subtree",
        path=str(tmp_path),
        kind="existing",
    )
    db.add(project)
    db.flush()
    root = DesignScope(
        project_id=project.id,
        name="Root",
        depth=0,
        status=DesignStatus.approved,
    )
    db.add(root)
    db.flush()
    child = DesignScope(
        project_id=project.id,
        parent_scope_id=root.id,
        name="Child",
        depth=1,
        status=DesignStatus.approved,
    )
    db.add(child)
    db.commit()

    async def fake_impact(db, project, scopes):
        return ImplementationImpactAnalysis(
            summary="Both scopes require implementation",
            affected=[{"scope_id": item.id, "reason": "not implemented"} for item in scopes],
        )

    async def fake_preview(
        db,
        project,
        scope,
        instruction="",
        *,
        batch_id=None,
        force_new=False,
        precomputed_dependency_baseline=None,
    ):
        del instruction, force_new, precomputed_dependency_baseline
        run = ImplementationRun(
            project_id=project.id,
            scope_id=scope.id,
            batch_id=batch_id,
            status=JobStatus.queued,
            design_revision=scope.revision,
            plan_type="full",
            plan={
                "summary": scope.name,
                "files": [],
                "commands": [],
                "tests": [],
            },
            summary=scope.name,
        )
        db.add(run)
        db.commit()
        db.refresh(run)
        return run

    monkeypatch.setattr(
        "app.routers.implementations.analyze_implementation_impact",
        fake_impact,
    )
    monkeypatch.setattr(
        "app.routers.implementations.preview_implementation",
        fake_preview,
    )
    monkeypatch.setattr("app.routers.implementations.launch", lambda run_id=None: None)
    disable_preview_background_task(monkeypatch)

    with TestClient(app) as client:
        preview = client.post(
            f"/api/v1/scopes/{root.id}/implementation-batches/preview",
            json={"instruction": ""},
        )
        assert preview.status_code == 200, preview.text
        batch = preview.json()
        assert batch["status"] == "planning"
        asyncio.run(build_implementation_batch_preview(batch["id"], ""))
        batch = client.get(f"/api/v1/implementation-batches/{batch['id']}").json()
        assert len(batch["tasks"]) == 2
        assert len(batch["dependencies"]) == 1

        approved = client.post(f"/api/v1/implementation-batches/{batch['id']}/approve")
        assert approved.status_code == 200, approved.text

    dependency = db.scalar(
        select(ImplementationDependency).where(ImplementationDependency.batch_id == batch["id"])
    )
    assert dependency is not None
    assert next_queued_run_id() == dependency.depends_on_id


def test_generated_plan_auto_declares_frontend_shared_type_contract_change():
    plan = ImplementationPlan(
        summary="新增展示层公共日志类型",
        files=[
            {
                "path": "frontend/src/types/logEntry.ts",
                "action": "create",
                "content": "export interface LogEntry { id: string }\n",
            }
        ],
        validation={"mode": "component", "commands": []},
    )

    normalize_contract_changes(plan)

    assert plan.contract_changes == ["frontend/src/types/logEntry.ts"]


def test_recursive_batch_preview_failure_cleans_partial_runs(
    monkeypatch,
    db,
    tmp_path: Path,
):
    project = Project(
        name="Recursive Failure",
        slug="recursive-failure",
        goal="Do not keep partial batches",
        path=str(tmp_path),
        kind="existing",
    )
    db.add(project)
    db.flush()
    root = DesignScope(
        project_id=project.id,
        name="Root",
        depth=0,
        status=DesignStatus.approved,
    )
    db.add(root)
    db.flush()
    child = DesignScope(
        project_id=project.id,
        parent_scope_id=root.id,
        name="Child",
        depth=1,
        status=DesignStatus.approved,
    )
    db.add(child)
    db.commit()

    async def fake_impact(db, project, scopes):
        return ImplementationImpactAnalysis(
            summary="Both scopes require implementation",
            affected=[{"scope_id": item.id, "reason": "not implemented"} for item in scopes],
        )

    async def fake_preview(
        db,
        project,
        scope,
        instruction="",
        *,
        batch_id=None,
        force_new=False,
        precomputed_dependency_baseline=None,
    ):
        del instruction, force_new, precomputed_dependency_baseline
        if scope.id == root.id:
            raise RuntimeError("model stopped mid-batch")
        run = ImplementationRun(
            project_id=project.id,
            scope_id=scope.id,
            batch_id=batch_id,
            status=JobStatus.queued,
            design_revision=scope.revision,
            plan_type="full",
            plan={
                "summary": scope.name,
                "files": [],
                "commands": [],
                "tests": [],
            },
            summary=scope.name,
        )
        db.add(run)
        db.commit()
        db.refresh(run)
        return run

    monkeypatch.setattr(
        "app.routers.implementations.analyze_implementation_impact",
        fake_impact,
    )
    monkeypatch.setattr(
        "app.routers.implementations.preview_implementation",
        fake_preview,
    )
    disable_preview_background_task(monkeypatch)

    with TestClient(app) as client:
        response = client.post(
            f"/api/v1/scopes/{root.id}/implementation-batches/preview",
            json={"instruction": ""},
        )
        assert response.status_code == 200, response.text
        batch = response.json()

    asyncio.run(build_implementation_batch_preview(batch["id"], ""))
    db.expire_all()
    stored = db.get(ImplementationBatch, batch["id"])
    assert stored is not None
    assert stored.status == "failed"
    assert "递归实现计划生成失败" in stored.impact_analysis["summary"]
    assert db.scalar(select(ImplementationRun).where(ImplementationRun.scope_id == child.id)) is None

    async def repaired_preview(
        db,
        project,
        scope,
        instruction="",
        *,
        batch_id=None,
        force_new=False,
        precomputed_dependency_baseline=None,
    ):
        del instruction, force_new, precomputed_dependency_baseline
        run = ImplementationRun(
            project_id=project.id,
            scope_id=scope.id,
            batch_id=batch_id,
            status=JobStatus.queued,
            design_revision=scope.revision,
            plan_type="full",
            plan={
                "summary": scope.name,
                "files": [],
                "commands": [],
                "tests": [],
            },
            summary=scope.name,
        )
        db.add(run)
        db.commit()
        db.refresh(run)
        return run

    monkeypatch.setattr(
        "app.routers.implementations.preview_implementation",
        repaired_preview,
    )
    with TestClient(app) as client:
        retry = client.post(
            f"/api/v1/implementation-batches/{batch['id']}/retry-preview",
            json={"instruction": "补充共享能力约束后重试"},
        )
        assert retry.status_code == 200, retry.text
        assert retry.json()["status"] == "planning"
    asyncio.run(build_implementation_batch_preview(batch["id"], "补充共享能力约束后重试"))
    db.expire_all()
    db.refresh(stored)
    assert stored.status == "draft"


def test_recursive_batch_preview_serializes_same_file_writers_without_failing(
    monkeypatch,
    db,
    tmp_path: Path,
):
    project = Project(
        name="Recursive Coordination",
        slug="recursive-coordination",
        goal="Preview conflicting plans",
        path=str(tmp_path),
        kind="existing",
    )
    db.add(project)
    db.flush()
    root = DesignScope(
        project_id=project.id,
        name="展示层",
        depth=0,
        status=DesignStatus.approved,
    )
    db.add(root)
    db.flush()
    first = DesignScope(
        project_id=project.id,
        parent_scope_id=root.id,
        name="日志列表",
        depth=1,
        status=DesignStatus.approved,
    )
    second = DesignScope(
        project_id=project.id,
        parent_scope_id=root.id,
        name="实时流",
        depth=1,
        status=DesignStatus.approved,
    )
    db.add_all([first, second])
    db.commit()

    async def fake_impact(db, project, scopes):
        return ImplementationImpactAnalysis(
            summary="All scopes require implementation",
            affected=[{"scope_id": item.id, "reason": "not implemented"} for item in scopes],
        )

    async def fake_preview(
        db,
        project,
        scope,
        instruction="",
        *,
        batch_id=None,
        force_new=False,
        precomputed_dependency_baseline=None,
    ):
        del instruction, force_new, precomputed_dependency_baseline
        path = "frontend/src/components/shared/TimestampDisplay.tsx"
        run = ImplementationRun(
            project_id=project.id,
            scope_id=scope.id,
            batch_id=batch_id,
            status=JobStatus.queued,
            design_revision=scope.revision,
            plan_type="full",
            plan={
                "summary": scope.name,
                "files": [
                    {
                        "path": path,
                        "action": "create",
                        "content": "export function TimestampDisplay() { return null }\n",
                    }
                ],
                "validation": {"mode": "component", "commands": []},
            },
            summary=scope.name,
        )
        db.add(run)
        db.commit()
        db.refresh(run)
        return run

    monkeypatch.setattr(
        "app.routers.implementations.analyze_implementation_impact",
        fake_impact,
    )
    monkeypatch.setattr(
        "app.routers.implementations.preview_implementation",
        fake_preview,
    )
    disable_preview_background_task(monkeypatch)

    with TestClient(app) as client:
        preview = client.post(
            f"/api/v1/scopes/{root.id}/implementation-batches/preview",
            json={"instruction": ""},
        )
        assert preview.status_code == 200, preview.text
        batch = preview.json()
        asyncio.run(build_implementation_batch_preview(batch["id"], ""))
        batch = client.get(f"/api/v1/implementation-batches/{batch['id']}").json()

        assert batch["status"] == "draft"
        assert len(batch["tasks"]) == 3
        assert batch["impact_analysis"]["serialized_write_paths"] == [
            "frontend/src/components/shared/TimestampDisplay.tsx"
        ]
        assert batch["impact_analysis"].get("coordination_conflicts") is None
        assert len(batch["dependencies"]) >= 1

        approved = client.post(f"/api/v1/implementation-batches/{batch['id']}/approve")
        assert approved.status_code == 200, approved.text


def test_recursive_batch_boundary_violation_creates_retryable_preview_task(
    monkeypatch,
    db,
    tmp_path: Path,
):
    project = Project(
        name="Recursive Boundary",
        slug="recursive-boundary",
        goal="Keep partial preview tasks",
        path=str(tmp_path),
        kind="existing",
    )
    db.add(project)
    db.flush()
    root = DesignScope(
        project_id=project.id,
        name="展示层",
        depth=0,
        status=DesignStatus.approved,
    )
    db.add(root)
    db.flush()
    child = DesignScope(
        project_id=project.id,
        parent_scope_id=root.id,
        name="日志条目组件",
        depth=1,
        status=DesignStatus.approved,
    )
    db.add(child)
    db.commit()

    async def fake_impact(db, project, scopes):
        return ImplementationImpactAnalysis(
            summary="Both scopes require implementation",
            affected=[{"scope_id": item.id, "reason": "not implemented"} for item in scopes],
        )

    async def fake_preview(
        db,
        project,
        scope,
        instruction="",
        *,
        batch_id=None,
        force_new=False,
        precomputed_dependency_baseline=None,
    ):
        del instruction, force_new, precomputed_dependency_baseline
        if scope.id == root.id:
            raise TaskBoundaryViolation(
                {
                    "exception_type": "TaskBoundaryViolation",
                    "message": "实现计划违反任务边界",
                    "output": "共享契约文件未声明 contract_changes：frontend/src/types/logEntry.ts",
                    "recommended_escalation": "upgrade_contract",
                }
            )
        run = ImplementationRun(
            project_id=project.id,
            scope_id=scope.id,
            batch_id=batch_id,
            status=JobStatus.queued,
            design_revision=scope.revision,
            plan_type="full",
            plan={
                "summary": scope.name,
                "files": [],
                "validation": {"mode": "component", "commands": []},
            },
            summary=scope.name,
        )
        db.add(run)
        db.commit()
        db.refresh(run)
        return run

    monkeypatch.setattr(
        "app.routers.implementations.analyze_implementation_impact",
        fake_impact,
    )
    monkeypatch.setattr(
        "app.routers.implementations.preview_implementation",
        fake_preview,
    )
    monkeypatch.setattr("app.routers.implementations.launch", lambda run_id=None: None)
    disable_preview_background_task(monkeypatch)

    with TestClient(app) as client:
        preview = client.post(
            f"/api/v1/scopes/{root.id}/implementation-batches/preview",
            json={"instruction": ""},
        )
        assert preview.status_code == 200, preview.text
        batch = preview.json()
        asyncio.run(build_implementation_batch_preview(batch["id"], ""))
        batch = client.get(f"/api/v1/implementation-batches/{batch['id']}").json()

        assert batch["status"] == "draft"
        assert len(batch["tasks"]) == 2
        blocked = next(task for task in batch["tasks"] if task["run"]["scope_id"] == root.id)
        assert blocked["run"]["stage"] == "waiting_solution"
        assert blocked["run"]["status"] == "interrupted"
        assert blocked["run"]["solution_options"]
        assert "boundary_failures" in batch["impact_analysis"]

        approve_all = client.post(f"/api/v1/implementation-batches/{batch['id']}/approve")
        assert approve_all.status_code == 409
        approve_child = client.post(
            f"/api/v1/implementation-batches/{batch['id']}/scopes/{child.id}/approve"
        )
        assert approve_child.status_code == 200, approve_child.text


def test_recursive_batch_scope_approval_queues_dependency_subtree(
    monkeypatch,
    db,
    tmp_path: Path,
):
    project = Project(
        name="Recursive Scope Approval",
        slug="recursive-scope-approval",
        goal="Confirm implementation per subtree",
        path=str(tmp_path),
        kind="existing",
    )
    db.add(project)
    db.flush()
    root = DesignScope(
        project_id=project.id,
        name="Root",
        depth=0,
        status=DesignStatus.approved,
    )
    db.add(root)
    db.flush()
    child = DesignScope(
        project_id=project.id,
        parent_scope_id=root.id,
        name="Child",
        depth=1,
        status=DesignStatus.approved,
    )
    db.add(child)
    db.flush()
    grandchild = DesignScope(
        project_id=project.id,
        parent_scope_id=child.id,
        name="Grandchild",
        depth=2,
        status=DesignStatus.approved,
    )
    db.add(grandchild)
    db.commit()

    async def fake_impact(db, project, scopes):
        return ImplementationImpactAnalysis(
            summary="All scopes require implementation",
            affected=[{"scope_id": item.id, "reason": "not implemented"} for item in scopes],
        )

    async def fake_preview(
        db,
        project,
        scope,
        instruction="",
        *,
        batch_id=None,
        force_new=False,
        precomputed_dependency_baseline=None,
    ):
        del instruction, force_new, precomputed_dependency_baseline
        run = ImplementationRun(
            project_id=project.id,
            scope_id=scope.id,
            batch_id=batch_id,
            status=JobStatus.queued,
            design_revision=scope.revision,
            plan_type="full",
            plan={
                "summary": scope.name,
                "files": [],
                "commands": [],
                "tests": [],
            },
            summary=scope.name,
        )
        db.add(run)
        db.commit()
        db.refresh(run)
        return run

    monkeypatch.setattr(
        "app.routers.implementations.analyze_implementation_impact",
        fake_impact,
    )
    monkeypatch.setattr(
        "app.routers.implementations.preview_implementation",
        fake_preview,
    )
    monkeypatch.setattr("app.routers.implementations.launch", lambda run_id=None: None)
    disable_preview_background_task(monkeypatch)

    with TestClient(app) as client:
        preview = client.post(
            f"/api/v1/scopes/{root.id}/implementation-batches/preview",
            json={"instruction": ""},
        )
        assert preview.status_code == 200, preview.text
        batch = preview.json()
        asyncio.run(build_implementation_batch_preview(batch["id"], ""))

        child_approval = client.post(
            f"/api/v1/implementation-batches/{batch['id']}/scopes/{child.id}/approve"
        )
        assert child_approval.status_code == 200, child_approval.text
        assert child_approval.json()["status"] == "draft"

        root_approval = client.post(
            f"/api/v1/implementation-batches/{batch['id']}/scopes/{root.id}/approve"
        )
        assert root_approval.status_code == 200, root_approval.text
        assert root_approval.json()["status"] == "queued"

    runs = {
        run.scope_id: run
        for run in db.scalars(
            select(ImplementationRun).where(ImplementationRun.batch_id == batch["id"])
        ).all()
    }
    assert runs[child.id].job_id is not None
    assert runs[grandchild.id].job_id is not None
    assert runs[root.id].job_id is not None
    assert next_queued_run_id() == runs[grandchild.id].id


def test_recursive_implementation_preview_marks_expanding_scope_as_blocked(
    monkeypatch,
    db,
    tmp_path: Path,
):
    project = Project(
        name="Expanding",
        slug="expanding",
        goal="Wait for detailed design",
        path=str(tmp_path),
        kind="new",
    )
    db.add(project)
    db.flush()
    root = DesignScope(
        project_id=project.id,
        name="Root",
        status=DesignStatus.approved,
    )
    db.add(root)
    db.flush()
    expansion = DesignExpansionRun(
        project_id=project.id,
        root_scope_id=root.id,
        status=JobStatus.running,
    )
    db.add(expansion)
    db.commit()

    disable_preview_background_task(monkeypatch)

    with TestClient(app) as client:
        response = client.post(
            f"/api/v1/scopes/{root.id}/implementation-batches/preview",
            json={"instruction": ""},
        )

    # 放宽门控后不再整体 409，而是照常创建批次；具体层级由 readiness 标签体现被细化阻塞。
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "planning"
    readiness, block_reason, next_action = compute_scope_task_readiness(root, expansion)
    assert readiness == "blocked_by_design"
    assert block_reason
    assert next_action == "wait_expansion"


def test_recursive_implementation_preview_ignores_sibling_expansion(
    monkeypatch,
    db,
    tmp_path: Path,
):
    project = Project(
        name="Sibling Expanding",
        slug="sibling-expanding",
        goal="Only related branches block implementation",
        path=str(tmp_path),
        kind="new",
    )
    db.add(project)
    db.flush()
    parent = DesignScope(
        project_id=project.id,
        name="Parent",
        status=DesignStatus.approved,
    )
    db.add(parent)
    db.flush()
    current = DesignScope(
        project_id=project.id,
        parent_scope_id=parent.id,
        name="Current",
        status=DesignStatus.approved,
    )
    sibling = DesignScope(
        project_id=project.id,
        parent_scope_id=parent.id,
        name="Sibling",
        status=DesignStatus.approved,
    )
    db.add_all([current, sibling])
    db.flush()
    db.add(
        DesignExpansionRun(
            project_id=project.id,
            root_scope_id=sibling.id,
            status=JobStatus.running,
        )
    )
    db.commit()

    async def fake_impact(db, project, scopes):
        return ImplementationImpactAnalysis(summary="No current changes", affected=[])

    monkeypatch.setattr(
        "app.routers.implementations.analyze_implementation_impact",
        fake_impact,
    )
    disable_preview_background_task(monkeypatch)

    with TestClient(app) as client:
        response = client.post(
            f"/api/v1/scopes/{current.id}/implementation-batches/preview",
            json={"instruction": ""},
        )
        assert response.status_code == 200, response.text
        batch = response.json()

    asyncio.run(build_implementation_batch_preview(batch["id"], ""))
    db.expire_all()
    stored = db.get(ImplementationBatch, batch["id"])
    assert stored is not None
    assert stored.status == "completed"


def test_workbench_uses_only_linked_implementation_job(db, tmp_path: Path):
    project, _, run, job = implementation_fixture(db, tmp_path)
    db.add(
        Job(
            project_id=project.id,
            kind="operation",
            status=JobStatus.completed,
            message="组件实现任务已重新启动",
            result={"run_id": run.id},
        )
    )
    db.commit()

    with TestClient(app) as client:
        response = client.get(f"/api/v1/projects/{project.id}/implementation-workbench")

    assert response.status_code == 200
    payload = response.json()[0]
    assert payload["job"]["id"] == job.id
    assert payload["job"]["kind"] == "implementation"


def test_retry_clears_previous_batch_error(monkeypatch, db, tmp_path: Path):
    _, _, run, job = implementation_fixture(db, tmp_path)
    run.status = JobStatus.failed
    run.stage = "failed"
    job.status = JobStatus.failed
    job.error = "old error"
    job.result = {
        "run_id": run.id,
        "failed_command": "old command",
        "command_output": "old output",
    }
    db.commit()
    monkeypatch.setattr("app.routers.implementations.launch", lambda run_id: None)
    monkeypatch.setattr(
        "app.routers.implementations.launch_action_request",
        lambda action_id: None,
    )

    with TestClient(app) as client:
        response = client.post(f"/api/v1/implementations/{run.id}/retry")

    assert response.status_code == 200
    db.refresh(job)
    assert job.error is None
    assert job.result == {"run_id": run.id, "scope_id": run.scope_id}


def test_event_bus_never_blocks_when_subscriber_queue_is_full():
    async def scenario():
        bus = EventBus()
        queue: asyncio.Queue[dict] = asyncio.Queue(maxsize=1)
        queue.put_nowait({"type": "old"})
        bus._subscribers.add(queue)
        await asyncio.wait_for(bus.publish({"type": "latest"}), timeout=0.1)
        return queue.get_nowait()

    assert asyncio.run(scenario()) == {"type": "latest"}


def test_high_risk_command_in_existing_plan_becomes_approval(
    db,
    tmp_path: Path,
):
    project, scope, run, job = implementation_fixture(db, tmp_path)
    run.plan = {
        "summary": "Install Flutter dependency",
        "files": [],
        "validation": {
            "mode": "component",
            "commands": [
                {"command": "flutter pub add provider"},
                {"command": "test -f pubspec.yaml"},
            ],
        },
    }
    db.commit()

    with pytest.raises(ApprovalRequired):
        asyncio.run(_execute(db, project, scope, run, job))
    db.refresh(run)
    approval = db.query(ImplementationCommandApproval).one()

    assert run.stage == "waiting_approval"
    assert approval.command == "flutter pub add provider"
    assert [item["command"] for item in run.plan["validation"]["commands"]] == [
        "test -f pubspec.yaml"
    ]


def test_missing_executable_records_structured_failure(tmp_path: Path):
    with pytest.raises(CommandExecutionError) as captured:
        asyncio.run(run_command(tmp_path, "flutter test"))
    failure = captured.value.failure
    assert failure["exception_type"] == "FileNotFoundError"
    assert failure["missing_executable"] == "flutter"
    assert failure["argv"] == ["flutter", "test"]
    assert failure["exit_code"] == 127


def test_command_environment_disables_git_credential_prompts(tmp_path: Path):
    result = asyncio.run(run_command(tmp_path, "env"))

    assert result["exit_code"] == 0
    assert "GIT_TERMINAL_PROMPT=0" in result["output"]
    assert "GCM_INTERACTIVE=Never" in result["output"]
    assert "GIT_CONFIG_KEY_0=credential.helper" in result["output"]
    assert "GIT_CONFIG_VALUE_0=" in result["output"]
    assert "SSH_ASKPASS=/usr/bin/false" in result["output"]
    assert "GIT_SSH_COMMAND=ssh -o BatchMode=yes" in result["output"]
    assert "PIP_NO_INPUT=1" in result["output"]
    assert "NPM_CONFIG_USERCONFIG=/dev/null" in result["output"]
    assert "DOCKER_CONFIG=" in result["output"]
    assert "GH_CONFIG_DIR=" in result["output"]


def test_go_placeholder_module_fails_before_remote_resolution(tmp_path: Path):
    (tmp_path / "go.mod").write_text("module github.com/your-org/log-server\n\ngo 1.22\n")
    source = tmp_path / "internal" / "repository"
    source.mkdir(parents=True)
    (source / "storage.go").write_text(
        'package repository\nimport "github.com/your-org/log-server/internal/model"\n'
    )

    with pytest.raises(CommandExecutionError) as captured:
        asyncio.run(run_command(tmp_path, "go mod tidy"))

    failure = captured.value.failure
    assert failure["exception_type"] == "GoModuleImportMismatch"
    assert "占位 module" in failure["output"]
    assert "禁止尝试访问 GitHub 凭据" in failure["message"]


@pytest.mark.parametrize(
    ("filename", "content", "command"),
    [
        (
            "package.json",
            '{"dependencies":{"@your-org/shared":"git+https://github.com/your-org/shared.git"}}',
            "npm install",
        ),
        (
            "pyproject.toml",
            '[project]\nname="demo"\ndependencies=['
            '"shared @ git+https://github.com/your-org/shared.git"]\n',
            "python -m pip install .",
        ),
        (
            "Cargo.toml",
            '[package]\nname="demo"\nversion="0.1.0"\n'
            '[dependencies]\nshared={git="https://github.com/your-org/shared"}\n',
            "cargo check",
        ),
        (
            "pubspec.yaml",
            "name: demo\ndependencies:\n  shared:\n"
            "    git: https://github.com/your-org/shared.git\n",
            "flutter pub get",
        ),
        (
            "Package.swift",
            'dependencies: [.package(url: "https://github.com/your-org/shared", from: "1.0.0")]',
            "swift build",
        ),
        (
            "pom.xml",
            "<project><repositories><repository><url>"
            "https://github.com/your-org/maven"
            "</url></repository></repositories></project>",
            "mvn test",
        ),
        (
            "Gemfile",
            "gem 'shared', git: 'https://github.com/your-org/shared.git'\n",
            "bundle install",
        ),
        (
            "Podfile",
            "pod 'Shared', :git => 'https://github.com/your-org/shared.git'\n",
            "pod install",
        ),
        (
            "mix.exs",
            '{:shared, git: "https://github.com/your-org/shared.git"}\n',
            "mix deps.get",
        ),
        (
            "Dockerfile",
            "FROM ghcr.io/your-org/runtime:latest\n",
            "docker build .",
        ),
        (
            "main.tf",
            'module "shared" { source = "git::https://github.com/your-org/shared.git" }\n',
            "terraform init",
        ),
        (
            ".gitmodules",
            '[submodule "shared"]\n'
            "\tpath = shared\n"
            "\turl = https://github.com/your-org/shared.git\n",
            "git submodule update",
        ),
    ],
)
def test_placeholder_dependencies_fail_before_tool_execution(
    tmp_path: Path,
    filename: str,
    content: str,
    command: str,
):
    (tmp_path / filename).write_text(content)

    with pytest.raises(CommandExecutionError) as captured:
        asyncio.run(run_command(tmp_path, command))

    failure = captured.value.failure
    assert failure["exception_type"] == "DependencyReferenceMismatch"
    assert filename in failure["output"]
    assert "不会请求宿主机凭据" in failure["message"]


def test_embedded_dependency_credentials_are_rejected(tmp_path: Path):
    (tmp_path / "composer.json").write_text(
        '{"repositories":[{"type":"vcs","url":"https://user:secret@github.com/acme/private.git"}]}'
    )

    with pytest.raises(CommandExecutionError) as captured:
        asyncio.run(run_command(tmp_path, "composer install"))

    failure = captured.value.failure
    assert failure["exception_type"] == "DependencyReferenceMismatch"
    assert "嵌入了用户名或凭据" in failure["output"]


def test_dotnet_and_composer_credentials_are_noninteractive(tmp_path: Path):
    result = asyncio.run(run_command(tmp_path, "env"))

    assert "NUGET_CREDENTIALPROVIDER_SESSIONTOKENCACHE_ENABLED=false" in result["output"]
    assert "COMPOSER_NO_INTERACTION=1" in result["output"]
    assert "COMPOSER_AUTH={}" in result["output"]


def test_remote_auth_failure_is_structured_without_prompt(tmp_path: Path):
    executable = tmp_path / "fake-auth"
    executable.write_text(
        "#!/bin/sh\n"
        "echo 'fatal: could not read Username for https://github.com: "
        "terminal prompts disabled'\n"
        "exit 128\n"
    )
    executable.chmod(0o755)

    result = asyncio.run(run_command(tmp_path, "./fake-auth"))

    assert result["exit_code"] == 128
    assert result["exception_type"] == "RemoteCredentialRequired"
    assert "已阻止系统凭据交互" in result["message"]


def test_remote_git_commands_require_approval():
    risk, reason = classify_command("git fetch origin")

    assert risk == "approval_required"
    assert "远程 Git 仓库" in reason

    lfs_risk, _ = classify_command("git lfs pull")
    assert lfs_risk == "approval_required"


def test_missing_dart_repair_command_is_recoverable(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(CommandExecutionError) as captured:
        asyncio.run(run_command(tmp_path, "dart pub get"))
    failure = captured.value.failure
    assert failure["missing_executable"] == "dart"
    assert failure["exit_code"] == 127


def test_safe_repair_is_applied_and_full_validation_retries(
    monkeypatch,
    db,
    tmp_path: Path,
):
    project, scope, run, job = implementation_fixture(db, tmp_path)

    async def fake_repair(db, project, run, failure):
        return ImplementationRepairPlan(
            diagnosis="缺少验证文件",
            files=[
                {
                    "path": "fixed.txt",
                    "action": "create",
                    "content": "fixed\n",
                }
            ],
            commands=[],
        )

    monkeypatch.setattr(
        "app.services.implementation.generate_repair_plan",
        fake_repair,
    )

    asyncio.run(_execute(db, project, scope, run, job))
    db.refresh(run)
    db.refresh(scope)

    assert run.status == JobStatus.completed
    assert run.repair_attempts == 0
    assert scope.implementation_status == "up_to_date"
    assert scope.implemented_revision == run.design_revision
    assert (tmp_path / "fixed.txt").read_text() == "fixed\n"


def test_successful_repair_resets_rounds_before_next_failure(
    monkeypatch,
    db,
    tmp_path: Path,
):
    project, scope, run, job = implementation_fixture(db, tmp_path)
    run.plan = {
        "summary": "Repair two independent failures",
        "files": [],
        "validation": {
            "mode": "component",
            "commands": [
                {"command": "test -f first.txt"},
                {"command": "test -f second.txt"},
            ],
        },
    }
    seen_attempts: list[int] = []

    async def staged_repair(db, project, run, failure):
        seen_attempts.append(run.repair_attempts)
        filename = "first.txt" if failure["failed_command"] == "test -f first.txt" else "second.txt"
        return ImplementationRepairPlan(
            diagnosis=f"创建 {filename}",
            files=[
                {
                    "path": filename,
                    "action": "create",
                    "content": "fixed\n",
                }
            ],
            commands=[],
        )

    monkeypatch.setattr(
        "app.services.implementation.generate_repair_plan",
        staged_repair,
    )
    asyncio.run(_execute(db, project, scope, run, job))
    db.refresh(run)

    assert seen_attempts == [0, 0]
    assert run.status == JobStatus.completed
    assert run.repair_attempts == 0
    rounds = list(
        db.scalars(
            select(ImplementationRepairRound)
            .where(ImplementationRepairRound.implementation_id == run.id)
            .order_by(ImplementationRepairRound.round_number)
        )
    )
    assert [row.round_number for row in rounds] == [1, 2]


def test_invalid_compound_repair_falls_back_to_solution_choice(
    monkeypatch,
    db,
    tmp_path: Path,
):
    project, scope, run, job = implementation_fixture(db, tmp_path)
    calls = 0
    compound_command = (
        "mkdir -p .tools && curl -fsSL https://example.com/flutter.tar.xz "
        "-o .tools/flutter.tar.xz && tar xf .tools/flutter.tar.xz -C .tools "
        '&& export PATH="$PWD/.tools/flutter/bin:$PATH" && flutter test'
    )

    async def invalid_repair(db, project, run, failure):
        nonlocal calls
        calls += 1
        return ImplementationRepairPlan(
            diagnosis="尝试安装 Flutter",
            files=[],
            commands=[
                RepairCommand(
                    command=compound_command,
                    reason="安装缺失 Flutter SDK",
                    impact="修改宿主环境",
                )
            ],
        )

    async def unavailable_options(db, project, run, failure, repository_root):
        raise RuntimeError("model unavailable")

    monkeypatch.setattr(
        "app.services.implementation.generate_repair_plan",
        invalid_repair,
    )
    monkeypatch.setattr(
        "app.services.implementation.generate_solution_options",
        unavailable_options,
    )

    with pytest.raises(UserSolutionRequired):
        asyncio.run(_execute(db, project, scope, run, job))
    db.refresh(run)

    assert calls == 3
    assert run.repair_attempts == 0
    assert run.stage == "waiting_solution"
    assert run.status == JobStatus.interrupted
    assert len(run.solution_options) == 2
    assert "无法安全继续" in job.message


def test_repeated_patch_is_rejected_without_three_execution_rounds(monkeypatch, db, tmp_path: Path):
    project, scope, run, job = implementation_fixture(db, tmp_path)
    calls = 0

    async def ineffective_repair(db, project, run, failure):
        nonlocal calls
        calls += 1
        return ImplementationRepairPlan(
            diagnosis="尚未找到有效修复",
            files=[],
            commands=[],
        )

    monkeypatch.setattr(
        "app.services.implementation.generate_repair_plan",
        ineffective_repair,
    )

    async def solution_options(db, project, run, failure, repository_root):
        return ImplementationSolutionOptions(
            summary="请选择后续方向",
            options=[
                ImplementationSolutionOption(
                    id="rewrite",
                    title="重写验证目标",
                    description="创建缺失文件并调整实现。",
                    rationale="直接解决缺失文件。",
                    tradeoffs=["需要修改当前实现"],
                ),
                ImplementationSolutionOption(
                    id="reduce_scope",
                    title="缩小实现范围",
                    description="先完成最小可运行部分。",
                    rationale="减少当前阻塞因素。",
                    tradeoffs=["部分能力延后"],
                ),
            ],
        )

    monkeypatch.setattr(
        "app.services.implementation.generate_solution_options",
        solution_options,
    )

    with pytest.raises(UserSolutionRequired):
        asyncio.run(_execute(db, project, scope, run, job))
    db.refresh(run)

    assert calls == 4
    assert run.repair_attempts == 1
    assert run.stage == "waiting_solution"
    assert len(run.solution_options) == 2


def test_user_can_select_model_or_custom_repair_solution(
    monkeypatch,
    db,
    tmp_path: Path,
):
    _, _, run, job = implementation_fixture(db, tmp_path)
    run.status = JobStatus.interrupted
    run.stage = "waiting_solution"
    run.repair_attempts = 3
    run.solution_options = [
        {
            "id": "rewrite",
            "title": "重写实现",
            "description": "创建缺失文件",
            "rationale": "解决验证失败",
            "tradeoffs": [],
        }
    ]
    run.last_failure = {"failed_command": "test -f fixed.txt"}
    job.status = JobStatus.interrupted
    db.commit()

    async def directed_plan(db, project, run, solution):
        return ImplementationRepairPlan(
            diagnosis=f"采用方案：{solution['title']}",
            files=[
                {
                    "path": "fixed.txt",
                    "action": "create",
                    "content": "fixed\n",
                }
            ],
            commands=[],
        )

    monkeypatch.setattr(
        "app.routers.implementations.generate_directed_repair_plan",
        directed_plan,
    )
    monkeypatch.setattr("app.routers.implementations.launch", lambda run_id: None)

    with TestClient(app) as client:
        response = client.post(
            f"/api/v1/implementations/{run.id}/select-repair-solution",
            json={"option_id": "rewrite"},
        )

    assert response.status_code == 202
    asyncio.run(execute_action_request(response.json()["id"]))
    db.refresh(run)
    assert run.status == JobStatus.queued
    assert run.selected_solution["id"] == "rewrite"
    assert run.repair_attempts == 4
    assert any(item["path"] == "fixed.txt" for item in run.plan["files"])


def test_high_risk_repair_waits_for_single_use_approval(
    monkeypatch,
    db,
    tmp_path: Path,
):
    project, scope, run, job = implementation_fixture(db, tmp_path)

    async def risky_repair(db, project, run, failure):
        return ImplementationRepairPlan(
            diagnosis="需要安装缺失依赖",
            files=[],
            commands=[
                RepairCommand(
                    command="npm install missing-package",
                    reason="安装验证所需依赖",
                    impact="修改项目依赖和锁文件",
                )
            ],
        )

    monkeypatch.setattr(
        "app.services.implementation.generate_repair_plan",
        risky_repair,
    )

    with pytest.raises(ApprovalRequired):
        asyncio.run(_execute(db, project, scope, run, job))
    db.refresh(run)
    approval = db.query(ImplementationCommandApproval).one()

    assert run.stage == "waiting_approval"
    assert run.status == JobStatus.interrupted
    assert approval.status == "pending"
    assert approval.command == "npm install missing-package"

    monkeypatch.setattr("app.routers.implementations.launch", lambda run_id: None)
    with TestClient(app) as client:
        response = client.post(f"/api/v1/implementation-command-approvals/{approval.id}/approve")
        duplicate = client.post(f"/api/v1/implementation-command-approvals/{approval.id}/approve")

    assert response.status_code == 200
    assert duplicate.status_code == 409
    db.refresh(approval)
    assert approval.status == "approved"


def test_user_suggestion_rewrites_pending_command(
    monkeypatch,
    db,
    tmp_path: Path,
):
    project, _, run, job = implementation_fixture(db, tmp_path)
    run.status = JobStatus.interrupted
    run.stage = "waiting_approval"
    job.status = JobStatus.interrupted
    approval = ImplementationCommandApproval(
        implementation_id=run.id,
        command="npm install package",
        command_hash=__import__("hashlib").sha256(b"npm install package").hexdigest(),
        reason="安装依赖",
        impact="修改锁文件",
        risk="approval_required",
        status="pending",
    )
    db.add(approval)
    db.commit()

    async def revised_command(db, run, approval, suggestion):
        return RepairCommand(
            command="project-linter --check",
            reason=f"按建议处理：{suggestion}",
            impact="只读取项目文件",
        )

    async def safe_assessment(db, project, commands):
        return [
            CommandRiskDecision(
                command=commands[0],
                risk="safe",
                reason="只执行静态检查",
                impact="无持久副作用",
            )
        ]

    monkeypatch.setattr(
        "app.routers.implementations.generate_revised_command",
        revised_command,
    )
    monkeypatch.setattr(
        "app.routers.implementations.assess_command_risks",
        safe_assessment,
    )
    monkeypatch.setattr("app.routers.implementations.launch", lambda run_id: None)

    with TestClient(app) as client:
        response = client.post(
            f"/api/v1/implementation-command-approvals/{approval.id}/revise",
            json={"suggestion": "不要安装依赖，改用现有工具检查"},
        )

    assert response.status_code == 200
    db.refresh(run)
    db.refresh(approval)
    assert approval.status == "superseded"
    assert run.status == JobStatus.queued
    assert run.cumulative_repairs[-1]["commands"][0]["command"] == ("project-linter --check")


def test_command_risk_policy_keeps_permanent_dangers_forbidden():
    assert classify_command("npm install package")[0] == "approval_required"
    assert classify_command("rm -rf build")[0] == "approval_required"
    assert classify_command("sudo rm -rf /")[0] == "forbidden"
    assert classify_command("ssh host command")[0] == "forbidden"


def test_implementation_plan_allows_design_referenced_planned_capability(
    monkeypatch,
    db,
    tmp_path: Path,
):
    project = Project(
        name="Capability Implementation",
        slug="capability-implementation",
        goal="Use planned design contracts",
        path=str(tmp_path),
        kind="existing",
    )
    db.add(project)
    db.flush()
    scope = DesignScope(
        project_id=project.id,
        name="展示层",
        status=DesignStatus.approved,
    )
    scope.nodes.append(
        DesignNode(
            node_key="stream_client",
            kind="function",
            label="订阅日志实时流",
            description="订阅日志事件并更新展示状态。",
            details={"capability_refs": ["capability:interface:log-stream"]},
            position={"x": 0, "y": 0},
        )
    )
    db.add(scope)
    db.add(
        SharedCapability(
            project_id=project.id,
            stable_key="capability:interface:log-stream",
            category="interface",
            name="日志实时流接口",
            summary="约束日志实时流的订阅签名与事件载荷。",
            provider="业务服务层",
            source="design",
            status="needs_review",
            implementation_status="planned",
            instructions={
                "signature": "subscribeLogStream(filter) -> AsyncIterator<LogEvent>",
                "contract_role": "design_constraint",
                "usage_semantics": "planned 状态仍可作为接口设计规范引用。",
                "interface_contract": {
                    "inputs": [{"name": "filter", "type": "LogFilter"}],
                    "outputs": [{"name": "event", "type": "LogEvent"}],
                },
            },
        )
    )
    db.commit()

    async def empty_selection(*args, **kwargs):
        return []

    class FakeClient:
        context_window_tokens = 128000
        output_reserve_tokens = 8000

        def __init__(self, provider):
            del provider

        async def complete_json(self, **kwargs):
            assert kwargs["schema"] is ImplementationPlan
            assert "capability:interface:log-stream" in kwargs["prompt"]
            return ImplementationPlan(
                summary="按日志实时流接口约束实现展示层订阅。",
                files=[],
                validation={"mode": "component", "commands": []},
                capability_refs=["capability:interface:log-stream"],
            )

    provider = type(
        "Provider",
        (),
        {"context_window_tokens": 128000, "output_reserve_tokens": 8000},
    )()
    monkeypatch.setattr("app.services.implementation.active_provider", lambda db: provider)
    monkeypatch.setattr("app.services.implementation.OpenAICompatibleClient", FakeClient)
    monkeypatch.setattr("app.services.implementation.select_capabilities", empty_selection)
    monkeypatch.setattr("app.services.implementation.current_commit", lambda path: "abc123")
    monkeypatch.setattr(
        "app.services.implementation.latest_technology",
        lambda db, project_id, require_approved=False: {"summary": "已确认技术路线"},
    )

    plan, _, _ = asyncio.run(generate_implementation_plan(db, project, scope))

    assert plan.capability_refs == ["capability:interface:log-stream"]


def test_implementation_plan_materializes_missing_design_capability_ref(
    monkeypatch,
    db,
    tmp_path: Path,
):
    project = Project(
        name="Materialize Capability Ref",
        slug="materialize-capability-ref",
        goal="Use design capability refs",
        path=str(tmp_path),
        kind="existing",
    )
    db.add(project)
    db.flush()
    scope = DesignScope(
        project_id=project.id,
        name="展示层",
        status=DesignStatus.approved,
    )
    scope.nodes.append(
        DesignNode(
            node_key="stream_client",
            kind="function",
            label="订阅日志实时流",
            description="订阅日志事件并更新展示状态。",
            details={"capability_refs": ["capability:function:stream-client"]},
            position={"x": 0, "y": 0},
        )
    )
    db.add(scope)
    db.commit()

    async def empty_selection(*args, **kwargs):
        return []

    class FakeClient:
        context_window_tokens = 128000
        output_reserve_tokens = 8000

        def __init__(self, provider):
            del provider

        async def complete_json(self, **kwargs):
            assert kwargs["schema"] is ImplementationPlan
            return ImplementationPlan(
                summary="按设计共享契约实现展示层订阅。",
                files=[],
                validation={"mode": "component", "commands": []},
                capability_refs=["capability:function:stream-client"],
            )

    provider = type(
        "Provider",
        (),
        {"context_window_tokens": 128000, "output_reserve_tokens": 8000},
    )()
    monkeypatch.setattr("app.services.implementation.active_provider", lambda db: provider)
    monkeypatch.setattr("app.services.implementation.OpenAICompatibleClient", FakeClient)
    monkeypatch.setattr("app.services.implementation.select_capabilities", empty_selection)
    monkeypatch.setattr("app.services.implementation.current_commit", lambda path: "abc123")
    monkeypatch.setattr(
        "app.services.implementation.latest_technology",
        lambda db, project_id, require_approved=False: {"summary": "已确认技术路线"},
    )

    plan, _, _ = asyncio.run(generate_implementation_plan(db, project, scope))

    stored = db.scalar(
        select(SharedCapability).where(
            SharedCapability.project_id == project.id,
            SharedCapability.stable_key == "capability:function:stream-client",
        )
    )
    assert plan.capability_refs == ["capability:function:stream-client"]
    assert stored is not None
    assert stored.status == "needs_review"
    assert stored.implementation_status == "planned"


def test_implementation_plan_asks_model_to_allow_frontend_root_validation_context(
    monkeypatch,
    db,
    tmp_path: Path,
):
    project = Project(
        name="Frontend Context",
        slug="frontend-context",
        goal="Implement frontend display layer",
        path=str(tmp_path),
        kind="existing",
    )
    db.add(project)
    db.flush()
    scope = DesignScope(
        project_id=project.id,
        name="展示层",
        status=DesignStatus.approved,
        nodes=[
            DesignNode(
                node_key="log_view",
                kind="component",
                label="日志视图",
                description="展示日志列表。",
                position={"x": 0, "y": 0},
            )
        ],
    )
    db.add(scope)
    db.commit()

    async def empty_selection(*args, **kwargs):
        return []

    class FakeClient:
        context_window_tokens = 128000
        output_reserve_tokens = 8000

        def __init__(self, provider):
            del provider

        async def complete_json(self, **kwargs):
            if kwargs["schema"] is ImplementationPlan:
                return ImplementationPlan(
                    summary="实现展示层日志视图。",
                    files=[
                        {
                            "path": "frontend/src/logs/LogView.tsx",
                            "action": "create",
                            "content": "export function LogView() { return null }\n",
                        }
                    ],
                    owned_paths=["frontend/src/logs"],
                    validation={
                        "mode": "component",
                        "commands": [
                            {
                                "command": "cd frontend && npx tsc --noEmit",
                                "purpose": "验证前端类型",
                                "paths": ["frontend/."],
                                "interface_ids": [],
                            }
                        ],
                    },
                )
            assert kwargs["schema"] is ValidationContextPathAssessment
            assert '"frontend"' in kwargs["prompt"]
            return ValidationContextPathAssessment(
                decisions=[
                    {
                        "path": "frontend",
                        "allow": True,
                        "classification": "project_context",
                        "reason": "当前任务是展示层实现，frontend 是前端应用根目录。",
                    }
                ]
            )

    provider = type(
        "Provider",
        (),
        {"context_window_tokens": 128000, "output_reserve_tokens": 8000},
    )()
    monkeypatch.setattr("app.services.implementation.active_provider", lambda db: provider)
    monkeypatch.setattr("app.services.implementation.OpenAICompatibleClient", FakeClient)
    monkeypatch.setattr("app.services.implementation.select_capabilities", empty_selection)
    monkeypatch.setattr("app.services.implementation.current_commit", lambda path: "abc123")
    monkeypatch.setattr(
        "app.services.implementation.latest_technology",
        lambda db, project_id, require_approved=False: {"summary": "前端使用现有 TypeScript"},
    )

    plan, _, _ = asyncio.run(generate_implementation_plan(db, project, scope))

    assert plan.validation.owned_paths == ["frontend"]
    assert plan.validation.commands[0].paths == ["frontend/."]


def test_implementation_plan_records_semantic_boundary_decisions(
    monkeypatch,
    db,
    tmp_path: Path,
):
    project = Project(
        name="Semantic Boundary Plan",
        slug="semantic-boundary-plan",
        goal="允许必要的跨层级胶水代码修改",
        path=str(tmp_path),
        kind="existing",
    )
    db.add(project)
    db.flush()
    scope = DesignScope(
        project_id=project.id,
        name="Caller",
        status=DesignStatus.approved,
        nodes=[
            DesignNode(
                node_key="caller",
                label="调用方",
                kind="component",
                description="需要更新 handler 胶水代码。",
                position={"x": 0, "y": 0},
            )
        ],
    )
    other_scope = DesignScope(
        project_id=project.id,
        name="Handler",
        status=DesignStatus.implemented,
    )
    db.add_all([scope, other_scope])
    db.flush()
    db.add(
        ImplementationRun(
            project_id=project.id,
            scope_id=other_scope.id,
            status=JobStatus.completed,
            plan={
                "summary": "handler",
                "files": [
                    {
                        "path": "backend/internal/handler/grpc_handler.go",
                        "action": "create",
                        "content": "package handler\n",
                    }
                ],
                "validation": {"mode": "component", "commands": []},
                "owned_paths": ["backend/internal/handler"],
            },
            summary="handler",
        )
    )
    db.commit()

    async def empty_selection(*args, **kwargs):
        return []

    class FakeClient:
        context_window_tokens = 128000
        output_reserve_tokens = 8000

        def __init__(self, provider):
            del provider

        async def complete_json(self, **kwargs):
            if kwargs["schema"] is ImplementationPlan:
                return ImplementationPlan(
                    summary="更新调用方依赖的 handler 胶水代码。",
                    files=[
                        {
                            "path": "backend/internal/handler/grpc_handler.go",
                            "action": "update",
                            "content": "package handler\n",
                        }
                    ],
                    validation={"mode": "component", "commands": []},
                    owned_paths=["backend/internal"],
                )
            assert kwargs["schema"] is TaskBoundaryAssessment
            candidates = json.loads(
                kwargs["prompt"]
                .split("候选边界问题：", 1)[1]
                .split("\n仓库、设计与项目契约上下文：", 1)[0]
            )
            return TaskBoundaryAssessment(
                decisions=[
                    {
                        "candidate_id": candidate["candidate_id"],
                        "path": candidate["path"],
                        "problem": candidate["problem"],
                        "allow": True,
                        "classification": "cross_scope_required",
                        "reason": "当前设计需要更新 handler 胶水代码完成协同实现。",
                        "owner_scope_id": candidate["owner_scope_id"],
                        "boundary": candidate["boundary"],
                    }
                    for candidate in candidates
                ]
            )

    provider = type(
        "Provider",
        (),
        {"context_window_tokens": 128000, "output_reserve_tokens": 8000},
    )()
    monkeypatch.setattr("app.services.implementation.active_provider", lambda db: provider)
    monkeypatch.setattr("app.services.implementation.OpenAICompatibleClient", FakeClient)
    monkeypatch.setattr("app.services.implementation.select_capabilities", empty_selection)
    monkeypatch.setattr("app.services.implementation.current_commit", lambda path: "abc123")
    monkeypatch.setattr(
        "app.services.implementation.latest_technology",
        lambda db, project_id, require_approved=False: {"summary": "后端使用现有 Go 模块"},
    )

    plan, _, _ = asyncio.run(generate_implementation_plan(db, project, scope))

    assert plan.boundary_decisions
    assert {decision.classification for decision in plan.boundary_decisions} == {
        "cross_scope_required"
    }
    validate_plan_contract_boundaries(db, project, scope, plan)


def test_implementation_plan_allows_ready_planned_capability_without_selection(
    monkeypatch,
    db,
    tmp_path: Path,
):
    project = Project(
        name="Unselected Capability",
        slug="unselected-capability",
        goal="Use ready planned contracts",
        path=str(tmp_path),
        kind="existing",
    )
    db.add(project)
    db.flush()
    scope = DesignScope(
        project_id=project.id,
        name="业务服务层",
        status=DesignStatus.approved,
    )
    db.add(scope)
    db.add(
        SharedCapability(
            project_id=project.id,
            stable_key="capability:type:log-event",
            category="type",
            name="LogEvent",
            summary="日志事件的数据结构约定。",
            provider="展示层",
            source="design",
            status="ready",
            implementation_status="planned",
            instructions={
                "contract_role": "design_constraint",
                "usage_semantics": "planned 状态仍可作为类型契约引用。",
                "interface_contract": {"type": "LogEvent"},
            },
        )
    )
    db.commit()

    async def empty_selection(*args, **kwargs):
        return []

    class FakeClient:
        context_window_tokens = 128000
        output_reserve_tokens = 8000

        def __init__(self, provider):
            del provider

        async def complete_json(self, **kwargs):
            assert kwargs["schema"] is ImplementationPlan
            return ImplementationPlan(
                summary="按 LogEvent 类型契约实现日志服务。",
                files=[],
                validation={"mode": "component", "commands": []},
                capability_refs=["capability:type:log-event"],
            )

    provider = type(
        "Provider",
        (),
        {"context_window_tokens": 128000, "output_reserve_tokens": 8000},
    )()
    monkeypatch.setattr("app.services.implementation.active_provider", lambda db: provider)
    monkeypatch.setattr("app.services.implementation.OpenAICompatibleClient", FakeClient)
    monkeypatch.setattr("app.services.implementation.select_capabilities", empty_selection)
    monkeypatch.setattr("app.services.implementation.current_commit", lambda path: "abc123")
    monkeypatch.setattr(
        "app.services.implementation.latest_technology",
        lambda db, project_id, require_approved=False: {"summary": "已确认技术路线"},
    )

    plan, _, _ = asyncio.run(generate_implementation_plan(db, project, scope))

    assert plan.capability_refs == ["capability:type:log-event"]


def test_unknown_command_risk_is_decided_by_model(monkeypatch, db, tmp_path: Path):
    project, _, run, _ = implementation_fixture(db, tmp_path)
    run.plan = {
        "summary": "Custom linter",
        "files": [],
        "commands": ["project-linter --check"],
        "tests": [],
    }
    db.commit()

    class FakeClient:
        def __init__(self, provider):
            pass

        async def complete_json(self, **kwargs):
            assert kwargs["schema"] is CommandRiskAssessment
            return CommandRiskAssessment(
                decisions=[
                    CommandRiskDecision(
                        command="project-linter --check",
                        risk="safe",
                        reason="只读取隔离工作区并执行静态检查",
                        impact="无持久副作用",
                    )
                ]
            )

    monkeypatch.setattr(
        "app.services.implementation.active_provider",
        lambda db: object(),
    )
    monkeypatch.setattr(
        "app.services.implementation.OpenAICompatibleClient",
        FakeClient,
    )

    decisions = asyncio.run(assess_command_risks(db, project, ["project-linter --check"]))
    asyncio.run(prepare_plan_command_approvals(db, project, run))

    assert decisions[0].risk == "safe"
    assert run.plan["commands"] == ["project-linter --check"]
    assert db.query(ImplementationCommandApproval).count() == 0


def test_auto_command_review_only_approves_high_confidence_decisions(
    monkeypatch,
    db,
    tmp_path: Path,
):
    project, _, run, _ = implementation_fixture(db, tmp_path)
    run.auto_command_review = True
    approvals = [
        ImplementationCommandApproval(
            implementation_id=run.id,
            command="go mod tidy",
            command_hash=f"hash-{index}",
            reason="同步项目依赖",
            impact="修改项目模块文件",
            risk="approval_required",
            status="pending",
        )
        for index in range(2)
    ]
    db.add_all(approvals)
    db.commit()
    decisions = iter(
        [
            CommandAutoReviewDecision(
                decision="auto_approve",
                confidence="high",
                reason="影响限制在项目依赖文件",
                safeguards=["在隔离 worktree 执行"],
            ),
            CommandAutoReviewDecision(
                decision="manual_review",
                confidence="low",
                reason="无法确认依赖变更范围",
                safeguards=[],
            ),
        ]
    )

    class FakeClient:
        def __init__(self, provider):
            del provider

        async def complete_json(self, **kwargs):
            assert kwargs["schema"] is CommandAutoReviewDecision
            return next(decisions)

    monkeypatch.setattr(
        "app.services.implementation.active_provider",
        lambda db: object(),
    )
    monkeypatch.setattr(
        "app.services.implementation.OpenAICompatibleClient",
        FakeClient,
    )

    asyncio.run(auto_review_pending_commands(db, project, run))
    db.commit()
    for approval in approvals:
        db.refresh(approval)

    assert approvals[0].status == "approved"
    assert approvals[0].auto_review["decision"] == "auto_approve"
    assert approvals[1].status == "pending"
    assert approvals[1].auto_review["decision"] == "manual_review"


def test_enabling_auto_review_resumes_waiting_task_when_all_commands_pass(
    monkeypatch,
    db,
    tmp_path: Path,
):
    _, _, run, job = implementation_fixture(db, tmp_path)
    run.status = JobStatus.interrupted
    run.stage = "waiting_approval"
    job.status = JobStatus.interrupted
    approval = ImplementationCommandApproval(
        implementation_id=run.id,
        command="go mod tidy",
        command_hash="review-hash",
        reason="同步项目依赖",
        impact="修改项目模块文件",
        risk="approval_required",
        status="pending",
    )
    db.add(approval)
    db.commit()

    async def approve_all(db, project, run):
        del project
        rows = list(
            db.scalars(
                select(ImplementationCommandApproval).where(
                    ImplementationCommandApproval.implementation_id == run.id
                )
            )
        )
        for row in rows:
            row.status = "approved"
            row.auto_review = {
                "decision": "auto_approve",
                "confidence": "high",
                "reason": "项目内依赖同步",
                "safeguards": [],
            }
        return rows

    monkeypatch.setattr(
        "app.routers.implementations.auto_review_pending_commands",
        approve_all,
    )
    monkeypatch.setattr("app.routers.implementations.launch", lambda run_id: None)

    with TestClient(app) as client:
        response = client.patch(
            f"/api/v1/implementations/{run.id}/auto-command-review",
            json={"enabled": True},
        )

    assert response.status_code == 200, response.text
    db.refresh(run)
    db.refresh(approval)
    assert run.auto_command_review is True
    assert run.status == JobStatus.queued
    assert approval.status == "approved"


def test_boundary_violation_is_structured_for_escalation(db, tmp_path: Path):
    project, scope, _, _ = implementation_fixture(db, tmp_path)
    other_scope = DesignScope(
        project_id=project.id,
        name="Handler",
        status=DesignStatus.implemented,
    )
    db.add(other_scope)
    db.flush()
    db.add(
        ImplementationRun(
            project_id=project.id,
            scope_id=other_scope.id,
            status=JobStatus.completed,
            plan={
                "summary": "handler",
                "files": [
                    {
                        "path": "backend/internal/handler/grpc_handler.go",
                        "action": "create",
                        "content": "package handler\n",
                    }
                ],
                "commands": [],
                "tests": [],
                "owned_paths": ["backend/internal/handler"],
            },
            summary="handler",
        )
    )
    db.commit()
    plan = ImplementationPlan(
        summary="cross module repair",
        files=[
            {
                "path": "backend/internal/handler/grpc_handler.go",
                "action": "update",
                "content": "package handler\n",
            }
        ],
        commands=[],
        tests=[],
        owned_paths=["backend/internal"],
    )

    with pytest.raises(TaskBoundaryViolation) as captured:
        validate_plan_contract_boundaries(db, project, scope, plan)

    failure = captured.value.failure
    assert failure["exception_type"] == "TaskBoundaryViolation"
    assert failure["recommended_escalation"] == "upgrade_project"
    assert "其他设计层级拥有" in failure["output"]


def test_semantic_boundary_review_can_allow_required_cross_scope_write(db, tmp_path: Path):
    project, scope, _, _ = implementation_fixture(db, tmp_path)
    other_scope = DesignScope(
        project_id=project.id,
        name="Handler",
        status=DesignStatus.implemented,
    )
    db.add(other_scope)
    db.flush()
    db.add(
        ImplementationRun(
            project_id=project.id,
            scope_id=other_scope.id,
            status=JobStatus.completed,
            plan={
                "summary": "handler",
                "files": [
                    {
                        "path": "backend/internal/handler/grpc_handler.go",
                        "action": "create",
                        "content": "package handler\n",
                    }
                ],
                "validation": {"mode": "component", "commands": []},
                "owned_paths": ["backend/internal/handler"],
            },
            summary="handler",
        )
    )
    db.commit()
    plan = ImplementationPlan(
        summary="cross scope glue",
        files=[
            {
                "path": "backend/internal/handler/grpc_handler.go",
                "action": "update",
                "content": "package handler\n",
            }
        ],
        validation={"mode": "component", "commands": []},
        owned_paths=["backend/internal"],
    )
    issues = collect_plan_boundary_issues(db, project, scope, plan)
    assert issues.review_candidates

    class FakeClient:
        async def complete_json(self, **kwargs):
            assert kwargs["schema"] is TaskBoundaryAssessment
            return TaskBoundaryAssessment(
                decisions=[
                    TaskBoundaryDecision(
                        candidate_id=candidate.candidate_id,
                        path=candidate.path,
                        problem=candidate.problem,
                        allow=True,
                        classification="cross_scope_required",
                        reason="当前层级需要更新共享 handler 胶水代码以完成设计。",
                        owner_scope_id=candidate.owner_scope_id,
                        boundary=candidate.boundary,
                    )
                    for candidate in issues.review_candidates
                ]
            )

    asyncio.run(
        review_and_validate_plan_contract_boundaries(
            db,
            project,
            scope,
            plan,
            FakeClient(),
            "repository context",
        )
    )

    assert len(plan.boundary_decisions) == len(issues.review_candidates)
    validate_plan_contract_boundaries(db, project, scope, plan)


def test_semantic_boundary_review_rejects_other_module_write(db, tmp_path: Path):
    project, scope, _, _ = implementation_fixture(db, tmp_path)
    other_scope = DesignScope(
        project_id=project.id,
        name="Handler",
        status=DesignStatus.implemented,
    )
    db.add(other_scope)
    db.flush()
    db.add(
        ImplementationRun(
            project_id=project.id,
            scope_id=other_scope.id,
            status=JobStatus.completed,
            plan={
                "summary": "handler",
                "files": [
                    {
                        "path": "backend/internal/handler/grpc_handler.go",
                        "action": "create",
                        "content": "package handler\n",
                    }
                ],
                "validation": {"mode": "component", "commands": []},
                "owned_paths": ["backend/internal/handler"],
            },
            summary="handler",
        )
    )
    db.commit()
    plan = ImplementationPlan(
        summary="cross module repair",
        files=[
            {
                "path": "backend/internal/handler/grpc_handler.go",
                "action": "update",
                "content": "package handler\n",
            }
        ],
        validation={"mode": "component", "commands": []},
        owned_paths=["backend/internal"],
    )
    issues = collect_plan_boundary_issues(db, project, scope, plan)

    class FakeClient:
        async def complete_json(self, **kwargs):
            assert kwargs["schema"] is TaskBoundaryAssessment
            return TaskBoundaryAssessment(
                decisions=[
                    TaskBoundaryDecision(
                        candidate_id=candidate.candidate_id,
                        path=candidate.path,
                        problem=candidate.problem,
                        allow=False,
                        classification="other_module",
                        reason="这是其他业务模块的私有实现。",
                        owner_scope_id=candidate.owner_scope_id,
                        boundary=candidate.boundary,
                    )
                    for candidate in issues.review_candidates
                ]
            )

    with pytest.raises(TaskBoundaryViolation) as captured:
        asyncio.run(
            review_and_validate_plan_contract_boundaries(
                db,
                project,
                scope,
                plan,
                FakeClient(),
                "repository context",
            )
        )

    assert captured.value.failure["recommended_escalation"] == "upgrade_project"
    assert "其他设计层级拥有" in captured.value.failure["output"]


def test_forged_boundary_decision_id_does_not_bypass_static_check(db, tmp_path: Path):
    project, scope, _, _ = implementation_fixture(db, tmp_path)
    other_scope = DesignScope(
        project_id=project.id,
        name="Handler",
        status=DesignStatus.implemented,
    )
    db.add(other_scope)
    db.flush()
    db.add(
        ImplementationRun(
            project_id=project.id,
            scope_id=other_scope.id,
            status=JobStatus.completed,
            plan={
                "summary": "handler",
                "files": [
                    {
                        "path": "backend/internal/handler/grpc_handler.go",
                        "action": "create",
                        "content": "package handler\n",
                    }
                ],
                "validation": {"mode": "component", "commands": []},
                "owned_paths": ["backend/internal/handler"],
            },
            summary="handler",
        )
    )
    db.commit()
    plan = ImplementationPlan(
        summary="forged decision",
        files=[
            {
                "path": "backend/internal/handler/grpc_handler.go",
                "action": "update",
                "content": "package handler\n",
            }
        ],
        validation={"mode": "component", "commands": []},
        owned_paths=["backend/internal"],
        boundary_decisions=[
            TaskBoundaryDecision(
                candidate_id="not-current-candidate",
                path="backend/internal/handler/grpc_handler.go",
                problem="文件 backend/internal/handler/grpc_handler.go 已由其他设计层级拥有，必须提升为项目级或契约任务",
                allow=True,
                classification="cross_scope_required",
                reason="伪造的旧裁决不能放行。",
                owner_scope_id=other_scope.id,
            )
        ],
    )

    with pytest.raises(TaskBoundaryViolation):
        validate_plan_contract_boundaries(db, project, scope, plan)


def test_boundary_solution_can_upgrade_to_project_task(
    monkeypatch,
    db,
    tmp_path: Path,
):
    _, scope, run, job = implementation_fixture(db, tmp_path)
    run.status = JobStatus.interrupted
    run.stage = "waiting_solution"
    run.last_failure = {
        "exception_type": "TaskBoundaryViolation",
        "message": "实现计划违反任务边界",
        "output": "grpc_handler.go 由其他层级拥有",
    }
    run.solution_options = [
        {
            "id": "project",
            "title": "升级为项目级任务",
            "description": "跨模块统一修复",
            "rationale": "需要修改多个模块",
            "tradeoffs": ["影响范围扩大"],
            "action": "upgrade_project",
            "instruction": "统一修复 handler 与 service 接口并完整验证",
        }
    ]
    job.status = JobStatus.interrupted
    db.commit()

    async def fake_project_plan(*args, **kwargs):
        return ProjectActionPlan(
            title="跨模块一致性修复",
            summary="统一 handler 与 service",
            files=[],
            commands=[],
            impact_analysis={
                "documentation_only": False,
                "affected": [{"scope_id": scope.id, "reason": "接口变化"}],
            },
        )

    monkeypatch.setattr(
        "app.routers.implementations.generate_project_action_plan",
        fake_project_plan,
    )
    monkeypatch.setattr(
        "app.routers.implementations.launch_project_action",
        lambda run_id: None,
    )
    monkeypatch.setattr(
        "app.routers.implementations.launch_action_request",
        lambda action_id: None,
    )

    with TestClient(app) as client:
        response = client.post(
            f"/api/v1/implementations/{run.id}/select-repair-solution",
            json={"option_id": "project"},
        )

    assert response.status_code == 202, response.text
    asyncio.run(execute_action_request(response.json()["id"]))
    db.refresh(run)
    db.refresh(job)
    project_action = db.scalar(
        select(ProjectActionRun).where(ProjectActionRun.project_id == run.project_id)
    )
    assert run.status == JobStatus.interrupted
    assert run.stage == "waiting_project_action"
    assert project_action is not None
    assert project_action.action_type == "custom"
    assert project_action.status == JobStatus.queued
    assert job.result["project_action_id"] == project_action.id


def test_preview_boundary_solution_retry_scoped_replaces_plan_without_launching(
    monkeypatch,
    db,
    tmp_path: Path,
):
    project = Project(
        name="Preview Boundary Retry",
        slug="preview-boundary-retry",
        goal="Retry preview plan inside boundary",
        path=str(tmp_path),
        kind="existing",
    )
    db.add(project)
    db.flush()
    scope = DesignScope(
        project_id=project.id,
        name="日志条目组件",
        status=DesignStatus.approved,
    )
    db.add(scope)
    db.flush()
    batch = ImplementationBatch(
        project_id=project.id,
        root_scope_id=scope.id,
        status="draft",
        design_snapshot={"scopes": [{"scope_id": scope.id, "name": scope.name}]},
        impact_analysis={"summary": "含边界阻塞", "affected": []},
    )
    db.add(batch)
    db.flush()
    run = ImplementationRun(
        project_id=project.id,
        scope_id=scope.id,
        batch_id=batch.id,
        status=JobStatus.interrupted,
        stage="waiting_solution",
        plan={
            "summary": "边界阻塞",
            "files": [],
            "validation": {"mode": "component", "commands": []},
        },
        summary="边界阻塞",
        last_failure={
            "exception_type": "TaskBoundaryViolation",
            "recommended_escalation": "upgrade_contract",
        },
        solution_options=[
            {
                "id": "retry",
                "title": "在当前组件边界内重试",
                "description": "不修改共享契约",
                "rationale": "可收敛到组件私有实现",
                "tradeoffs": [],
                "action": "retry_scoped",
                "instruction": "仅修改组件私有文件",
            }
        ],
    )
    db.add(run)
    db.commit()

    async def fake_generate_plan(*args, **kwargs):
        return (
            ImplementationPlan(
                summary="已收敛到组件边界",
                files=[
                    {
                        "path": "frontend/src/logs/LogEntry.tsx",
                        "action": "create",
                        "content": "export function LogEntry() { return null }\n",
                    }
                ],
                validation={"mode": "component", "commands": []},
                owned_paths=["frontend/src/logs"],
            ),
            "contract-fp",
            "head-sha",
        )

    launched: list[str | None] = []
    monkeypatch.setattr(
        "app.routers.implementations.generate_implementation_plan",
        fake_generate_plan,
    )
    monkeypatch.setattr("app.routers.implementations.launch", lambda run_id=None: launched.append(run_id))
    monkeypatch.setattr(
        "app.routers.implementations.launch_action_request",
        lambda action_id: None,
    )

    with TestClient(app) as client:
        response = client.post(
            f"/api/v1/implementations/{run.id}/select-repair-solution",
            json={"option_id": "retry"},
        )
        assert response.status_code == 202, response.text

    asyncio.run(execute_action_request(response.json()["id"]))
    db.refresh(run)
    db.refresh(batch)

    assert run.status == JobStatus.queued
    assert run.stage == "queued"
    assert run.job_id is None
    assert run.plan["summary"] == "已收敛到组件边界"
    assert batch.status == "draft"
    assert launched == []


def test_boundary_solution_can_upgrade_to_contract_task(
    monkeypatch,
    db,
    tmp_path: Path,
):
    _, _, run, job = implementation_fixture(db, tmp_path)
    run.status = JobStatus.interrupted
    run.stage = "waiting_solution"
    run.last_failure = {
        "exception_type": "TaskBoundaryViolation",
        "message": "公共类型冲突",
    }
    run.solution_options = [
        {
            "id": "contract",
            "title": "升级为契约任务",
            "description": "统一公共类型",
            "rationale": "多个消费者依赖旧接口",
            "tradeoffs": [],
            "action": "upgrade_contract",
            "instruction": "统一公共类型、接口及所有消费者",
        }
    ]
    job.status = JobStatus.interrupted
    db.commit()

    async def fake_project_plan(*args, **kwargs):
        return ProjectActionPlan(
            title="项目契约修复",
            summary="统一公共类型",
            files=[],
            commands=[],
            impact_analysis={"documentation_only": False, "affected": []},
        )

    monkeypatch.setattr(
        "app.routers.implementations.generate_project_action_plan",
        fake_project_plan,
    )
    monkeypatch.setattr(
        "app.routers.implementations.launch_project_action",
        lambda run_id: None,
    )
    monkeypatch.setattr(
        "app.routers.implementations.launch_action_request",
        lambda action_id: None,
    )

    with TestClient(app) as client:
        response = client.post(
            f"/api/v1/implementations/{run.id}/select-repair-solution",
            json={"option_id": "contract"},
        )

    assert response.status_code == 202, response.text
    asyncio.run(execute_action_request(response.json()["id"]))
    project_action = db.scalar(
        select(ProjectActionRun).where(ProjectActionRun.project_id == run.project_id)
    )
    assert project_action is not None
    assert project_action.action_type == "contract_repair"


def test_upgraded_project_action_blocks_all_queued_implementations(
    db,
    tmp_path: Path,
):
    project, scope, run, job = implementation_fixture(db, tmp_path)
    run.status = JobStatus.queued
    run.stage = "queued"
    job.status = JobStatus.queued
    project_job = Job(
        project_id=project.id,
        kind="project_action",
        status=JobStatus.queued,
        result={
            "project_action_id": "contract-action",
            "upgraded_from_implementation_id": run.id,
        },
    )
    db.add(project_job)
    db.flush()
    db.add(
        ProjectActionRun(
            project_id=project.id,
            job_id=project_job.id,
            action_type="contract_repair",
            status=JobStatus.queued,
            stage="queued",
            plan={},
        )
    )
    db.commit()

    assert next_queued_run_id() is None
