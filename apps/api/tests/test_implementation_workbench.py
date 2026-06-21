import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.events import EventBus
from app.main import app
from app.models import (
    DesignScope,
    DesignStatus,
    ImplementationCommandApproval,
    ImplementationDependency,
    ImplementationRepairRound,
    ImplementationRun,
    Job,
    JobStatus,
    Project,
    ProjectActionRun,
)
from app.routers.implementations import next_queued_run_id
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
    concise_implementation_title,
    prepare_plan_command_approvals,
    run_command,
    validate_plan_contract_boundaries,
)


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
            "commands": ["test -f fixed.txt"],
            "tests": [],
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
    ):
        del instruction, force_new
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

    with TestClient(app) as client:
        preview = client.post(
            f"/api/v1/scopes/{root.id}/implementation-batches/preview",
            json={"instruction": ""},
        )
        assert preview.status_code == 200, preview.text
        batch = preview.json()
        assert len(batch["tasks"]) == 2
        assert len(batch["dependencies"]) == 1

        approved = client.post(f"/api/v1/implementation-batches/{batch['id']}/approve")
        assert approved.status_code == 200, approved.text

    dependency = db.scalar(
        select(ImplementationDependency).where(ImplementationDependency.batch_id == batch["id"])
    )
    assert dependency is not None
    assert next_queued_run_id() == dependency.depends_on_id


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
        "commands": ["flutter pub add provider", "test -f pubspec.yaml"],
        "tests": [],
    }
    db.commit()

    with pytest.raises(ApprovalRequired):
        asyncio.run(_execute(db, project, scope, run, job))
    db.refresh(run)
    approval = db.query(ImplementationCommandApproval).one()

    assert run.stage == "waiting_approval"
    assert approval.command == "flutter pub add provider"
    assert run.plan["commands"] == ["test -f pubspec.yaml"]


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
        "commands": ["test -f first.txt", "test -f second.txt"],
        "tests": [],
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
