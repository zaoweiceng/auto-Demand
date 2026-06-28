import asyncio
from pathlib import Path

import pytest

from app.models import (
    DesignScope,
    DesignStatus,
    ImplementationCommandApproval,
    ImplementationRun,
    JobStatus,
    Project,
)
from app.schemas import ImplementationPlan
from app.services.implementation import (
    auto_review_pending_commands,
    plan_fingerprint,
    refresh_stale_implementation_plan,
    validate_plan_contract_boundaries,
)
from app.services.project_contracts import (
    build_contract_snapshot,
    is_contract_path,
    project_validation_commands,
    validate_local_references,
)
from app.services.workspace import run_git


def initialize_repository(root: Path) -> None:
    run_git(root, "init")
    run_git(root, "config", "user.name", "AutoDemand Test")
    run_git(root, "config", "user.email", "test@autodemand.local")
    (root / "README.md").write_text("# Test\n")
    run_git(root, "add", "--all")
    run_git(root, "commit", "-m", "initial")


def test_contract_snapshot_extracts_multiple_language_identities(tmp_path: Path):
    (tmp_path / "go.mod").write_text("module example.local/service\n\ngo 1.22\n")
    (tmp_path / "package.json").write_text(
        '{"name":"@acme/web","workspaces":["packages/*"],"scripts":{"test":"vitest run"}}'
    )
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "acme_api"\n')
    (tmp_path / "Cargo.toml").write_text('[package]\nname = "acme-worker"\nversion = "0.1.0"\n')
    (tmp_path / "pubspec.yaml").write_text("name: acme_mobile\n")
    (tmp_path / "shared" / "types").mkdir(parents=True)
    (tmp_path / "shared" / "types" / "user.ts").write_text("export interface User { id: string }\n")

    snapshot = build_contract_snapshot(tmp_path)
    identities = {
        item["name"]: item.get("module") or item.get("package") for item in snapshot["manifests"]
    }

    assert identities["go.mod"] == "example.local/service"
    assert identities["package.json"] == "@acme/web"
    assert identities["pyproject.toml"] == "acme_api"
    assert identities["Cargo.toml"] == "acme-worker"
    assert identities["pubspec.yaml"] == "acme_mobile"
    assert "shared/types/user.ts" in snapshot["protected_paths"]


def test_local_reference_validation_covers_go_typescript_and_dotnet(
    tmp_path: Path,
):
    (tmp_path / "go.mod").write_text("module acme/service\n")
    (tmp_path / "main.go").write_text('package main\nimport "acme/service/internal/missing"\n')
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "app.ts").write_text('import { value } from "./missing";\n')
    (tmp_path / "app.csproj").write_text(
        '<Project><ItemGroup><ProjectReference Include="missing.csproj" /></ItemGroup></Project>'
    )

    problems = validate_local_references(tmp_path)

    assert any("本地 Go 包" in item for item in problems)
    assert any("本地模块" in item for item in problems)
    assert any("不存在的项目" in item for item in problems)


def test_contract_paths_require_explicit_contract_changes(db, tmp_path: Path):
    project = Project(
        name="Ownership",
        slug="ownership",
        goal="Protect contracts",
        path=str(tmp_path),
        kind="existing",
    )
    db.add(project)
    db.flush()
    scope = DesignScope(
        project_id=project.id,
        name="Service",
        status=DesignStatus.approved,
    )
    db.add(scope)
    db.flush()
    plan = ImplementationPlan(
        summary="修改共享模型",
        files=[
            {
                "path": "src/shared/types.ts",
                "action": "update",
                "content": "export type Id = string;\n",
            }
        ],
        commands=[],
        tests=[],
        owned_paths=["src/service"],
    )

    assert is_contract_path("src/shared/types.ts")
    with pytest.raises(ValueError, match="contract_changes"):
        validate_plan_contract_boundaries(db, project, scope, plan)


def test_typescript_config_is_project_contract_path(db, tmp_path: Path):
    project = Project(
        name="Config ownership",
        slug="config-ownership",
        goal="Protect shared config",
        path=str(tmp_path),
        kind="existing",
    )
    db.add(project)
    db.flush()
    scope = DesignScope(
        project_id=project.id,
        name="Log badge",
        status=DesignStatus.approved,
    )
    db.add(scope)
    db.flush()
    plan = ImplementationPlan(
        summary="修改 TypeScript 配置",
        files=[
            {
                "path": "frontend/tsconfig.json",
                "action": "update",
                "content": '{"compilerOptions":{"strict":true}}\n',
            }
        ],
        commands=[],
        tests=[],
        owned_paths=["frontend/src/logs"],
    )

    assert is_contract_path("frontend/tsconfig.json")
    with pytest.raises(ValueError, match="contract_changes"):
        validate_plan_contract_boundaries(db, project, scope, plan)


def test_stale_plan_is_regenerated_against_current_contract(
    monkeypatch,
    db,
    tmp_path: Path,
):
    initialize_repository(tmp_path)
    project = Project(
        name="Stale",
        slug="stale",
        goal="Refresh plans",
        path=str(tmp_path),
        kind="existing",
    )
    db.add(project)
    db.flush()
    scope = DesignScope(
        project_id=project.id,
        name="Service",
        status=DesignStatus.approved,
    )
    db.add(scope)
    db.flush()
    run = ImplementationRun(
        project_id=project.id,
        scope_id=scope.id,
        status=JobStatus.queued,
        plan={
            "summary": "old",
            "files": [],
            "commands": [],
            "tests": [],
        },
        summary="old",
        planned_commit_sha="old-sha",
        contract_fingerprint="old-contract",
        plan_fingerprint="old-plan",
    )
    db.add(run)
    db.commit()

    replacement = ImplementationPlan(
        title="刷新服务实现",
        summary="new",
        files=[
            {
                "path": "src/service/main.py",
                "action": "create",
                "content": "VALUE = 1\n",
            }
        ],
        commands=[],
        tests=[],
        owned_paths=["src/service"],
    )

    async def fake_generate(*args, **kwargs):
        return replacement, "new-contract", "new-sha"

    monkeypatch.setattr(
        "app.services.implementation.generate_implementation_plan",
        fake_generate,
    )

    refreshed = asyncio.run(refresh_stale_implementation_plan(db, project, scope, run))

    assert refreshed is True
    assert run.plan["summary"] == "new"
    assert run.planned_commit_sha == "new-sha"
    assert run.contract_fingerprint == "new-contract"
    assert run.plan_fingerprint == plan_fingerprint(replacement)


def test_stale_command_approval_is_not_auto_executed(db, tmp_path: Path):
    initialize_repository(tmp_path)
    project = Project(
        name="Approval",
        slug="approval",
        goal="Reject stale context",
        path=str(tmp_path),
        kind="existing",
    )
    db.add(project)
    db.flush()
    scope = DesignScope(
        project_id=project.id,
        name="Service",
        status=DesignStatus.approved,
    )
    db.add(scope)
    db.flush()
    run = ImplementationRun(
        project_id=project.id,
        scope_id=scope.id,
        status=JobStatus.interrupted,
        stage="waiting_approval",
        auto_command_review=True,
        plan={"summary": "plan", "files": [], "commands": [], "tests": []},
        summary="plan",
        contract_fingerprint="old-contract",
    )
    db.add(run)
    db.flush()
    approval = ImplementationCommandApproval(
        implementation_id=run.id,
        command="npm install",
        command_hash="hash",
        status="pending",
        source_commit_sha="old-sha",
        contract_fingerprint="old-contract",
        plan_fingerprint="old-plan",
    )
    db.add(approval)
    db.commit()

    asyncio.run(auto_review_pending_commands(db, project, run))

    assert approval.status == "stale"
    assert approval.auto_review["reason"].startswith("审批上下文已过期")


def test_project_validation_commands_cover_common_stacks(tmp_path: Path):
    (tmp_path / "go.mod").write_text("module acme/service\n")
    (tmp_path / "Cargo.toml").write_text("[workspace]\nmembers=[]\n")
    (tmp_path / "package.json").write_text('{"scripts":{"test":"vitest run"}}')
    (tmp_path / "package-lock.json").write_text("{}")
    (tmp_path / "pyproject.toml").write_text("[project]\nname='api'\n")
    (tmp_path / "tests").mkdir()
    (tmp_path / "pubspec.yaml").write_text("name: mobile\n")
    (tmp_path / "test").mkdir()
    (tmp_path / "app.sln").write_text("")

    commands = project_validation_commands(tmp_path)

    assert "go test ./..." in commands
    assert "cargo test --workspace" in commands
    assert "npm run test" in commands
    assert "python -m pytest" in commands
    assert "flutter test" in commands
    assert "dotnet test app.sln" in commands
