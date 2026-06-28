import asyncio
from datetime import datetime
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
    ProjectActionCommandApproval,
    ProjectActionCommandRun,
    ProjectActionRun,
)
from app.schemas import CommandRiskDecision, ProjectActionPlan
from app.services.action_requests import execute_action_request
from app.services.project_actions import (
    complete_upgraded_implementation,
    earlier_implementation_is_active,
    execute_project_action,
    generate_project_action_plan,
    validate_project_action_plan,
)
from app.services.workspace import git_status, run_git


def prepare_repository(root: Path) -> None:
    run_git(root, "init")
    run_git(root, "config", "user.name", "AutoDemand Test")
    run_git(root, "config", "user.email", "test@autodemand.local")
    (root / ".gitignore").write_text(".autodemand-runtime/\n")
    run_git(root, "add", "--all")
    run_git(root, "commit", "-m", "initial")


def test_integration_action_unlocks_only_after_all_components_complete(db, tmp_path: Path):
    project = Project(
        name="Integration",
        slug="integration",
        goal="Run integration after components",
        path=str(tmp_path),
        kind="existing",
    )
    db.add(project)
    db.flush()
    ready = DesignScope(
        project_id=project.id,
        name="Ready",
        status=DesignStatus.implemented,
        revision=1,
        implemented_revision=1,
        implementation_status="up_to_date",
    )
    pending = DesignScope(
        project_id=project.id,
        name="Pending",
        status=DesignStatus.approved,
        revision=1,
        implementation_status="not_started",
    )
    db.add_all([ready, pending])
    db.commit()

    with TestClient(app) as client:
        catalog = client.get(
            f"/api/v1/projects/{project.id}/actions/catalog"
        ).json()
        integration = next(
            item for item in catalog if item["action_type"] == "integration_test"
        )
        assert integration["available"] is False
        assert any("Pending" in item for item in integration["blockers"])

        pending.status = DesignStatus.implemented
        pending.implemented_revision = pending.revision
        pending.implementation_status = "up_to_date"
        db.commit()

        catalog = client.get(
            f"/api/v1/projects/{project.id}/actions/catalog"
        ).json()
        integration = next(
            item for item in catalog if item["action_type"] == "integration_test"
        )
        assert integration["available"] is True
        assert integration["blockers"] == []


def test_integration_action_runs_full_project_validation(db, tmp_path: Path):
    (tmp_path / "package.json").write_text(
        '{"scripts":{"test":"node -e \\"process.exit(7)\\""}}'
    )
    prepare_repository(tmp_path)
    project = Project(
        name="Integration Validation",
        slug="integration-validation",
        goal="Run full project validation",
        path=str(tmp_path),
        kind="existing",
    )
    db.add(project)
    db.flush()
    scope = DesignScope(
        project_id=project.id,
        name="Ready",
        status=DesignStatus.implemented,
        revision=1,
        implemented_revision=1,
        implementation_status="up_to_date",
    )
    db.add(scope)
    job = Job(
        project_id=project.id,
        kind="project_action",
        status=JobStatus.queued,
        message="queued",
        result={},
    )
    db.add(job)
    db.flush()
    run = ProjectActionRun(
        project_id=project.id,
        job_id=job.id,
        action_type="integration_test",
        status=JobStatus.queued,
        stage="queued",
        max_repairs=0,
        plan=ProjectActionPlan(
            title="项目联调",
            summary="执行完整项目测试",
            files=[],
            validation={"mode": "project_integration"},
            impact_analysis={"documentation_only": False, "affected": []},
            diagnosis={"resolved_interfaces": []},
        ).model_dump(),
    )
    db.add(run)
    db.commit()

    asyncio.run(execute_project_action(run.id))
    db.refresh(run)
    commands = db.query(ProjectActionCommandRun).all()

    assert run.status == JobStatus.interrupted
    assert any(item.command == "npm run test" for item in commands)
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
        assert catalog["git_workspace"]["title"] == "Git 工作区清理"
        assert catalog["git_workspace"]["button_label"] == "清理/提交工作区"

        (tmp_path / "README.md").write_text("# Existing\n")
        (tmp_path / "doc").mkdir()
        response = client.get(f"/api/v1/projects/{project.id}/actions/catalog")
        catalog = {item["action_type"]: item for item in response.json()}
        assert catalog["readme"]["button_label"] == "更新README 文档"
        assert catalog["documentation"]["button_label"] == "更新项目文档"


def test_git_workspace_action_commits_dirty_worktree(db, tmp_path: Path):
    prepare_repository(tmp_path)
    (tmp_path / "manual-change.txt").write_text("manual")
    (tmp_path / ".DS_Store").write_text("finder metadata")
    (tmp_path / "Thumbs.db").write_text("windows thumbnail cache")
    (tmp_path / "Desktop.ini").write_text("windows folder metadata")
    (tmp_path / ".directory").write_text("linux folder metadata")
    (tmp_path / "notes.txt~").write_text("editor backup")
    (tmp_path / ".draft.swp").write_text("editor swap")
    (tmp_path / "scratch.tmp").write_text("temporary file")
    project = Project(
        name="Git Maintenance",
        slug="git-maintenance",
        goal="Clean dirty worktree",
        path=str(tmp_path),
        kind="existing",
    )
    db.add(project)
    db.flush()
    run = ProjectActionRun(
        project_id=project.id,
        action_type="git_workspace",
        instruction="保存当前人工修改",
        status=JobStatus.queued,
        stage="queued",
        plan=asyncio.run(
            generate_project_action_plan(db, project, "git_workspace", "")
        ).model_dump(),
    )
    db.add(run)
    db.flush()
    job = Job(
        project_id=project.id,
        kind="project_action",
        status=JobStatus.queued,
        message="项目功能任务已排队",
        result={"project_action_id": run.id},
    )
    db.add(job)
    db.flush()
    run.job_id = job.id
    db.commit()

    asyncio.run(execute_project_action(run.id))
    db.refresh(run)
    db.refresh(job)

    assert run.status == JobStatus.completed
    assert run.stage == "completed"
    assert run.commit_sha
    assert git_status(tmp_path)["dirty"] is False
    assert not (tmp_path / ".DS_Store").exists()
    assert not (tmp_path / "Thumbs.db").exists()
    assert not (tmp_path / "Desktop.ini").exists()
    assert not (tmp_path / ".directory").exists()
    assert not (tmp_path / "notes.txt~").exists()
    assert not (tmp_path / ".draft.swp").exists()
    assert not (tmp_path / "scratch.tmp").exists()
    assert ".DS_Store" in (tmp_path / ".gitignore").read_text()
    assert "Thumbs.db" in (tmp_path / ".gitignore").read_text()
    assert "*.swp" in (tmp_path / ".gitignore").read_text()
    assert "manual-change.txt" in run_git(tmp_path, "show", "--name-only", "--format=", "HEAD").stdout
    assert job.result["committed"] is True
    assert set(job.result["removed_files"]) == {
        ".DS_Store",
        ".directory",
        ".draft.swp",
        "Desktop.ini",
        "Thumbs.db",
        "notes.txt~",
        "scratch.tmp",
    }


def test_project_action_preview_does_not_write_until_approved(monkeypatch, db, tmp_path: Path):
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
            impact_analysis={"documentation_only": True, "affected": []},
        )

    monkeypatch.setattr("app.routers.project_actions.generate_project_action_plan", fake_plan)
    with TestClient(app) as client:
        response = client.post(
            f"/api/v1/projects/{project.id}/actions/preview",
            json={"action_type": "readme", "instruction": ""},
        )
        assert response.status_code == 200, response.text
        assert not (tmp_path / "README.md").exists()
        assert response.json()["stage"] == "draft"


def test_project_action_plan_retries_when_model_combines_shell_checks(
    monkeypatch,
    db,
    tmp_path: Path,
):
    project = Project(
        name="Contract Repair",
        slug="contract-repair",
        goal="Repair module contract",
        path=str(tmp_path),
        kind="existing",
    )
    db.add(project)
    db.commit()
    invalid = ProjectActionPlan(
        title="修复契约",
        summary="检查 Go 依赖",
        files=[],
        validation={
            "mode": "project_maintenance",
            "commands": [
                {
                    "command": (
                        "grep -q 'module log-server-backend' backend/go.mod "
                        "&& grep -q 'github.com/gin-gonic/gin' backend/go.mod "
                        "|| echo '依赖检查失败'"
                    )
                }
            ],
        },
        impact_analysis={"documentation_only": False, "affected": []},
    )
    corrected = ProjectActionPlan(
        title="修复契约",
        summary="检查 Go 依赖",
        files=[],
        validation={
            "mode": "project_maintenance",
            "commands": [
                {"command": "grep -q 'module log-server-backend' backend/go.mod"},
                {"command": "grep -q 'github.com/gin-gonic/gin' backend/go.mod"},
            ],
        },
        impact_analysis={"documentation_only": False, "affected": []},
    )
    prompts: list[str] = []

    class FakeClient:
        def __init__(self, provider):
            self.responses = [invalid, corrected]

        async def complete_json(self, *, system, prompt, schema, retries=2):
            prompts.append(prompt)
            return self.responses.pop(0)

    monkeypatch.setattr(
        "app.services.project_actions.active_provider",
        lambda session: object(),
    )
    monkeypatch.setattr(
        "app.services.project_actions.OpenAICompatibleClient",
        FakeClient,
    )

    plan = asyncio.run(
        generate_project_action_plan(
            db,
            project,
            "contract_repair",
            "统一 Go 模块契约",
        )
    )

    assert plan.validation.commands == corrected.validation.commands
    assert len(prompts) == 2
    assert "服务端校验错误" in prompts[1]
    assert "多项 grep、test、构建或检查必须拆成多个 commands 元素" in prompts[1]


def test_project_action_validation_normalizes_cd_command_output_redirection():
    plan = ProjectActionPlan(
        title="验证前端",
        summary="检查 TypeScript",
        files=[],
        validation={
            "mode": "project_maintenance",
            "commands": [
                {
                    "command": "cd frontend && npx tsc --noEmit 2>&1",
                    "purpose": "检查 TypeScript",
                    "paths": ["frontend/tsconfig.json"],
                    "interface_ids": [],
                }
            ],
        },
        impact_analysis={"documentation_only": False, "affected": []},
    )

    validate_project_action_plan(plan, action_type="custom")

    assert [item.command for item in plan.validation.commands] == [
        "cd frontend && npx tsc --noEmit"
    ]


def test_project_action_validation_strips_success_fallback_operator():
    plan = ProjectActionPlan(
        title="验证前端",
        summary="检查 Vitest",
        files=[],
        validation={
            "mode": "project_maintenance",
            "commands": [
                {
                    "command": "cd frontend && npx vitest run --reporter=verbose || exit 0",
                    "purpose": "检查前端测试",
                    "paths": ["frontend/package.json"],
                    "interface_ids": [],
                }
            ],
        },
        impact_analysis={"documentation_only": False, "affected": []},
    )

    validate_project_action_plan(plan, action_type="custom")

    assert [item.command for item in plan.validation.commands] == [
        "cd frontend && npx vitest run --reporter=verbose"
    ]


def test_project_action_validation_splits_semicolon_chain_and_strips_devnull_redirection():
    plan = ProjectActionPlan(
        title="验证前端",
        summary="准备依赖并检查 TypeScript",
        files=[],
        validation={
            "mode": "project_maintenance",
            "commands": [
                {
                    "command": (
                        "cd frontend && npm install --prefer-offline "
                        "2>/dev/null; npx tsc --noEmit"
                    ),
                    "purpose": "准备依赖并检查 TypeScript",
                    "paths": ["frontend/package.json", "frontend/tsconfig.json"],
                    "interface_ids": [],
                }
            ],
        },
        impact_analysis={"documentation_only": False, "affected": []},
    )

    validate_project_action_plan(plan, action_type="custom")

    assert [item.command for item in plan.validation.commands] == [
        "cd frontend && npm install --prefer-offline",
        "cd frontend && npx tsc --noEmit",
    ]


def test_project_action_executes_in_worktree_and_marks_impacted_scope(db, tmp_path: Path):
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
            validation={
                "mode": "project_maintenance",
                "commands": [{"command": "test -f project.conf"}],
            },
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


def test_upgraded_project_action_does_not_wait_for_queued_implementations(
    db,
    tmp_path: Path,
):
    project = Project(
        name="Barrier",
        slug="barrier",
        goal="Avoid upgrade deadlock",
        path=str(tmp_path),
        kind="existing",
    )
    db.add(project)
    db.flush()
    scope = DesignScope(
        project_id=project.id,
        name="Queued component",
        status=DesignStatus.approved,
    )
    db.add(scope)
    db.flush()
    implementation = ImplementationRun(
        project_id=project.id,
        scope_id=scope.id,
        status=JobStatus.queued,
        plan={"summary": "queued", "files": [], "commands": [], "tests": []},
        summary="queued",
    )
    db.add(implementation)
    db.flush()
    action_job = Job(
        project_id=project.id,
        kind="project_action",
        status=JobStatus.queued,
        result={
            "project_action_id": "action",
            "upgraded_from_implementation_id": implementation.id,
        },
    )
    db.add(action_job)
    db.flush()
    action = ProjectActionRun(
        project_id=project.id,
        job_id=action_job.id,
        action_type="contract_repair",
        status=JobStatus.queued,
        stage="queued",
        plan={},
    )
    db.add(action)
    db.commit()

    assert earlier_implementation_is_active(db, action) is False

    implementation.status = JobStatus.running
    db.commit()
    assert earlier_implementation_is_active(db, action) is True


def test_project_action_failure_offers_solution_options(db, tmp_path: Path):
    prepare_repository(tmp_path)
    project = Project(
        name="Solutions",
        slug="solutions",
        goal="Offer recovery choices",
        path=str(tmp_path),
        kind="existing",
    )
    db.add(project)
    db.flush()
    job = Job(
        project_id=project.id,
        kind="project_action",
        status=JobStatus.queued,
        message="queued",
        result={},
    )
    db.add(job)
    db.flush()
    run = ProjectActionRun(
        project_id=project.id,
        job_id=job.id,
        action_type="contract_repair",
        status=JobStatus.queued,
        stage="queued",
        max_repairs=0,
        plan=ProjectActionPlan(
            title="失败契约任务",
            summary="验证失败后需要方案",
            files=[],
            validation={
                "mode": "project_maintenance",
                "commands": [
                    {"command": "test -f missing-contract.txt"},
                    {"command": "echo should-not-run"},
                ],
            },
            impact_analysis={"documentation_only": False, "affected": []},
        ).model_dump(),
    )
    db.add(run)
    db.commit()

    asyncio.run(execute_project_action(run.id))
    db.refresh(run)
    db.refresh(job)

    assert run.status == JobStatus.interrupted
    assert run.stage == "waiting_solution"
    assert len(run.solution_options) >= 2
    assert run.last_failure["command_index"] == 1
    assert run.last_failure["command_count"] == 2
    command_runs = (
        db.query(ProjectActionCommandRun)
        .filter(ProjectActionCommandRun.project_action_id == run.id)
        .all()
    )
    assert [item.command for item in command_runs] == ["test -f missing-contract.txt"]
    assert job.result["preflight"] == "project_action_solution_required"


def test_naive_repair_timestamp_does_not_trigger_solution_prompt(
    monkeypatch,
    db,
    tmp_path: Path,
):
    prepare_repository(tmp_path)
    project = Project(
        name="Timezone Repair",
        slug="timezone-repair",
        goal="Repair deterministically",
        path=str(tmp_path),
        kind="existing",
    )
    db.add(project)
    db.flush()
    job = Job(
        project_id=project.id,
        kind="project_action",
        status=JobStatus.queued,
        result={},
    )
    db.add(job)
    db.flush()
    run = ProjectActionRun(
        project_id=project.id,
        job_id=job.id,
        action_type="contract_repair",
        status=JobStatus.queued,
        stage="queued",
        repair_started_at=datetime.now(),
        plan=ProjectActionPlan(
            title="创建验证文件",
            summary="先触发一次失败",
            files=[],
            validation={
                "mode": "project_maintenance",
                "commands": [{"command": "test -f fixed.txt"}],
            },
            impact_analysis={"documentation_only": False, "affected": []},
        ).model_dump(),
    )
    db.add(run)
    db.commit()

    async def repaired_plan(*args, **kwargs):
        return ProjectActionPlan(
            title="创建验证文件",
            summary="根据失败证据创建文件",
            files=[
                {
                    "path": "fixed.txt",
                    "action": "create",
                    "content": "fixed\n",
                }
            ],
            validation={
                "mode": "project_maintenance",
                "commands": [{"command": "test -f fixed.txt"}],
            },
            impact_analysis={"documentation_only": False, "affected": []},
            diagnosis={},
            repair_strategy="create_required_file",
        )

    monkeypatch.setattr(
        "app.services.project_actions.repair_project_action_plan",
        repaired_plan,
    )

    asyncio.run(execute_project_action(run.id))
    db.refresh(run)

    assert run.status == JobStatus.completed
    assert run.solution_options == []


def test_internal_executor_error_is_retryable_not_solution(
    monkeypatch,
    db,
    tmp_path: Path,
):
    prepare_repository(tmp_path)
    project = Project(
        name="Internal Error",
        slug="internal-error",
        goal="Do not invent business choices",
        path=str(tmp_path),
        kind="existing",
    )
    db.add(project)
    db.flush()
    job = Job(
        project_id=project.id,
        kind="project_action",
        status=JobStatus.queued,
        result={},
    )
    db.add(job)
    db.flush()
    run = ProjectActionRun(
        project_id=project.id,
        job_id=job.id,
        action_type="contract_repair",
        status=JobStatus.queued,
        stage="queued",
        plan=ProjectActionPlan(
            title="内部错误",
            summary="模拟执行器异常",
            files=[],
            impact_analysis={"documentation_only": False, "affected": []},
        ).model_dump(),
    )
    db.add(run)
    db.commit()

    def explode(*args, **kwargs):
        raise RuntimeError("executor bug")

    monkeypatch.setattr(
        "app.services.project_actions.with_mandatory_validation",
        explode,
    )

    asyncio.run(execute_project_action(run.id))
    db.refresh(run)
    db.refresh(job)

    assert run.stage == "failed"
    assert run.solution_options == []
    assert run.repair_state["blocker"] == "internal_error"
    assert job.result["preflight"] == "project_action_internal_error"


def test_project_action_solution_selection_regenerates_and_requeues(
    monkeypatch,
    db,
    tmp_path: Path,
):
    project = Project(
        name="Select Solution",
        slug="select-solution",
        goal="Regenerate project plan",
        path=str(tmp_path),
        kind="existing",
    )
    db.add(project)
    db.flush()
    job = Job(
        project_id=project.id,
        kind="project_action",
        status=JobStatus.interrupted,
        result={},
    )
    db.add(job)
    db.flush()
    run = ProjectActionRun(
        project_id=project.id,
        job_id=job.id,
        action_type="contract_repair",
        instruction="original",
        status=JobStatus.interrupted,
        stage="waiting_solution",
        plan={},
        repair_attempts=6,
        repair_state={"solution_count": 14},
        last_failure={"message": "network timeout"},
        solution_options=[
            {
                "id": "offline",
                "title": "使用本地环境",
                "description": "避免联网",
                "rationale": "网络不可用",
                "tradeoffs": [],
                "action": "directed_repair",
                "instruction": "使用本地缓存并重新验证",
            }
        ],
    )
    db.add(run)
    db.commit()

    async def fake_plan(*args, **kwargs):
        return ProjectActionPlan(
            title="离线契约修复",
            summary="使用本地环境",
            files=[],
            impact_analysis={"documentation_only": False, "affected": []},
        )

    monkeypatch.setattr(
        "app.routers.project_actions.generate_project_action_plan",
        fake_plan,
    )
    monkeypatch.setattr(
        "app.routers.project_actions.launch_project_action",
        lambda run_id: None,
    )
    monkeypatch.setattr(
        "app.routers.project_actions.launch_action_request",
        lambda action_id: None,
    )
    with TestClient(app) as client:
        response = client.post(
            f"/api/v1/project-actions/{run.id}/select-solution",
            json={"option_id": "offline"},
        )

    assert response.status_code == 202, response.text
    asyncio.run(execute_action_request(response.json()["id"]))
    db.refresh(run)
    assert run.status == JobStatus.queued
    assert run.stage == "queued"
    assert run.plan["title"] == "离线契约修复"
    assert run.selected_solution["id"] == "offline"
    assert run.repair_attempts == 6
    assert run.repair_state["solution_count"] == 15
    assert run.repair_state["base_instruction"] == "original"
    assert "network timeout" not in run.instruction


def test_project_action_auto_review_approves_safe_pending_commands(
    monkeypatch,
    db,
    tmp_path: Path,
):
    project = Project(
        name="Auto Review",
        slug="auto-review-project",
        goal="Review project commands",
        path=str(tmp_path),
        kind="existing",
    )
    db.add(project)
    db.flush()
    job = Job(
        project_id=project.id,
        kind="project_action",
        status=JobStatus.interrupted,
        result={},
    )
    db.add(job)
    db.flush()
    run = ProjectActionRun(
        project_id=project.id,
        job_id=job.id,
        action_type="contract_repair",
        status=JobStatus.interrupted,
        stage="waiting_approval",
        plan={},
    )
    db.add(run)
    db.flush()
    approval = ProjectActionCommandApproval(
        project_action_id=run.id,
        command="go mod tidy",
        command_hash="hash",
        status="pending",
    )
    db.add(approval)
    db.commit()

    async def safe_decision(db, project, commands):
        return [
            CommandRiskDecision(
                command=commands[0],
                risk="safe",
                reason="隔离项目内同步",
                impact="项目依赖文件",
            )
        ]

    monkeypatch.setattr(
        "app.routers.project_actions.assess_command_risks",
        safe_decision,
    )
    monkeypatch.setattr(
        "app.routers.project_actions.launch_project_action",
        lambda run_id: None,
    )
    with TestClient(app) as client:
        response = client.patch(
            f"/api/v1/project-actions/{run.id}/auto-command-review",
            json={"enabled": True},
        )

    assert response.status_code == 200, response.text
    db.refresh(run)
    db.refresh(approval)
    assert run.auto_command_review is True
    assert run.status == JobStatus.queued
    assert approval.status == "approved"
