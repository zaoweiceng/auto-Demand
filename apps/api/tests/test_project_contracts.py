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
    auto_fix_placeholder_identities,
    build_contract_snapshot,
    is_contract_path,
    project_validation_commands,
    revalidate_contracts,
    validate_contract_snapshot,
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


# ── Contract Repair Tests ──


class FakePlaceholderClient:
    """模拟 LLM 客户端，返回修复后的文件内容。"""
    context_window_tokens = 128000
    output_reserve_tokens = 8000

    def __init__(self, provider=None):
        pass

    async def complete_json(self, *, system, prompt, schema, retries=2):
        # Extract file path and content from prompt to determine the fix
        if "go.mod" in prompt and "github.com/your-org/" in prompt:
            fixed = prompt.split("```\n")[1].split("\n```")[0].replace(
                "github.com/your-org/", "github.com/autodemand/"
            )
        elif "go.mod" in prompt and "github.com/example/" in prompt:
            fixed = prompt.split("```\n")[1].split("\n```")[0].replace(
                "github.com/example/", "github.com/autodemand/"
            )
        elif "package.json" in prompt and "@your-scope/" in prompt:
            fixed = prompt.split("```\n")[1].split("\n```")[0].replace(
                "@your-scope/", "@autodemand/"
            )
        elif "pyproject.toml" in prompt and "your-app" in prompt:
            fixed = prompt.split("```\n")[1].split("\n```")[0].replace(
                'name = "your-app"', 'name = "autodemand"'
            )
        elif "Cargo.toml" in prompt and "your-crate" in prompt:
            fixed = prompt.split("```\n")[1].split("\n```")[0].replace(
                'name = "your-crate"', 'name = "autodemand"'
            )
        elif "pubspec.yaml" in prompt and "your_app" in prompt:
            fixed = prompt.split("```\n")[1].split("\n```")[0].replace(
                "name: your_app", "name: autodemand"
            )
        elif "composer.json" in prompt and "your-vendor" in prompt:
            fixed = prompt.split("```\n")[1].split("\n```")[0].replace(
                "your-vendor/your-package", "autodemand/autodemand"
            )
        elif ".gemspec" in prompt and "your-gem" in prompt:
            fixed = prompt.split("```\n")[1].split("\n```")[0].replace(
                's.name = "your-gem"', 's.name = "autodemand"'
            )
        elif "Gemfile" in prompt and "your-rails" in prompt:
            fixed = prompt.split("```\n")[1].split("\n```")[0].replace(
                'gem "your-rails"', 'gem "autodemand"'
            )
        elif ".csproj" in prompt and "YourApp" in prompt:
            fixed = prompt.split("```\n")[1].split("\n```")[0].replace(
                "YourApp", "AutoDemand"
            )
        elif "setup.py" in prompt and "your-package" in prompt:
            fixed = prompt.split("```\n")[1].split("\n```")[0].replace(
                'name="your-package"', 'name="autodemand"'
            )
        else:
            fixed = prompt.split("```\n")[1].split("\n```")[0]
        return type("Result", (), {"path": "", "action": "update", "content": fixed})()


class TestAutoFixPlaceholderIdentities:
    def test_fixes_go_mod_placeholder(self, tmp_path: Path):
        initialize_repository(tmp_path)
        (tmp_path / "go.mod").write_text("module github.com/your-org/myapp\n\ngo 1.22\n")
        run_git(tmp_path, "add", "--all")
        run_git(tmp_path, "commit", "-m", "add go.mod with placeholder")

        client = FakePlaceholderClient()
        problems = ["go.mod 包含占位模块、包名或仓库标识"]
        files = asyncio.run(auto_fix_placeholder_identities(tmp_path, problems, client))

        assert len(files) == 1
        assert files[0]["path"] == "go.mod"
        content = (tmp_path / "go.mod").read_text()
        assert "github.com/your-org/" not in content
        assert "github.com/autodemand/" in content

    def test_fixes_package_json_placeholder(self, tmp_path: Path):
        initialize_repository(tmp_path)
        (tmp_path / "package.json").write_text('{"name": "@your-scope/app"}')
        run_git(tmp_path, "add", "--all")
        run_git(tmp_path, "commit", "-m", "add package.json with placeholder")

        client = FakePlaceholderClient()
        problems = ["package.json 包含占位模块、包名或仓库标识"]
        files = asyncio.run(auto_fix_placeholder_identities(tmp_path, problems, client))

        assert len(files) == 1
        content = (tmp_path / "package.json").read_text()
        assert "@your-scope/" not in content

    def test_no_files_when_no_problems(self, tmp_path: Path):
        initialize_repository(tmp_path)
        client = FakePlaceholderClient()
        files = asyncio.run(auto_fix_placeholder_identities(tmp_path, [], client))
        assert files == []


# ── Multi-Language Placeholder Detection ──


class TestRevalidateContracts:
    def test_revalidate_clears_after_fix(self, tmp_path: Path):
        initialize_repository(tmp_path)
        (tmp_path / "go.mod").write_text("module github.com/realorg/app\n\ngo 1.22\n")
        (tmp_path / "main.go").write_text('package main\nimport "github.com/realorg/app/lib"\n')
        (tmp_path / "lib").mkdir()
        (tmp_path / "lib/lib.go").write_text("package lib\n")
        run_git(tmp_path, "add", "--all")
        run_git(tmp_path, "commit", "-m", "valid project")

        changed = {"go.mod", "main.go"}
        problems = revalidate_contracts(tmp_path, changed, "project_maintenance")
        assert problems == []

    def test_revalidate_detects_missing_import(self, tmp_path: Path):
        initialize_repository(tmp_path)
        (tmp_path / "go.mod").write_text("module example.local/app\n\ngo 1.22\n")
        (tmp_path / "main.go").write_text(
            'package main\nimport "example.local/app/nonexistent"\n'
        )
        run_git(tmp_path, "add", "--all")
        run_git(tmp_path, "commit", "-m", "broken import")

        changed = {"main.go"}
        problems = revalidate_contracts(tmp_path, changed, "project_maintenance")
        assert len(problems) > 0
        assert any("不存在" in p for p in problems)

    def test_revalidate_detects_placeholder_import(self, tmp_path: Path):
        initialize_repository(tmp_path)
        (tmp_path / "go.mod").write_text("module example.local/app\n\ngo 1.22\n")
        (tmp_path / "main.go").write_text(
            'package main\nimport "github.com/your-org/sdk"\n'
        )
        run_git(tmp_path, "add", "--all")
        run_git(tmp_path, "commit", "-m", "placeholder import")

        changed = {"main.go"}
        problems = revalidate_contracts(tmp_path, changed, "project_maintenance")
        assert len(problems) > 0
        assert any("占位" in p for p in problems)


class TestValidateContractSnapshot:
    def test_detects_placeholder_in_manifest(self, tmp_path: Path):
        initialize_repository(tmp_path)
        (tmp_path / "go.mod").write_text("module github.com/example/app\n\ngo 1.22\n")
        run_git(tmp_path, "add", "--all")
        run_git(tmp_path, "commit", "-m", "placeholder")

        snapshot = build_contract_snapshot(tmp_path)
        problems = validate_contract_snapshot(tmp_path, snapshot)
        assert len(problems) > 0

    def test_clean_project_passes(self, tmp_path: Path):
        initialize_repository(tmp_path)
        (tmp_path / "go.mod").write_text("module github.com/realorg/app\n\ngo 1.22\n")
        run_git(tmp_path, "add", "--all")
        run_git(tmp_path, "commit", "-m", "clean")

        snapshot = build_contract_snapshot(tmp_path)
        problems = validate_contract_snapshot(tmp_path, snapshot)
        assert problems == []


# ── Multi-Language Placeholder Tests ──


class TestMultiLanguagePlaceholderDetection:
    def test_python_pyproject_placeholder_detected(self, tmp_path: Path):
        initialize_repository(tmp_path)
        (tmp_path / "pyproject.toml").write_text('[project]\nname = "your-app"\n')
        run_git(tmp_path, "add", "--all")
        run_git(tmp_path, "commit", "-m", "python placeholder")

        from app.services.project_contracts import validate_scoped_contract_files
        problems = validate_scoped_contract_files(tmp_path, {"pyproject.toml"})
        assert len(problems) > 0

    def test_rust_cargo_placeholder_detected(self, tmp_path: Path):
        initialize_repository(tmp_path)
        (tmp_path / "Cargo.toml").write_text('[package]\nname = "your-crate"\nversion = "0.1.0"\n')
        run_git(tmp_path, "add", "--all")
        run_git(tmp_path, "commit", "-m", "rust placeholder")

        from app.services.project_contracts import validate_scoped_contract_files
        problems = validate_scoped_contract_files(tmp_path, {"Cargo.toml"})
        assert len(problems) > 0

    def test_dart_pubspec_placeholder_detected(self, tmp_path: Path):
        initialize_repository(tmp_path)
        (tmp_path / "pubspec.yaml").write_text("name: your_app\n")
        run_git(tmp_path, "add", "--all")
        run_git(tmp_path, "commit", "-m", "dart placeholder")

        from app.services.project_contracts import validate_scoped_contract_files
        problems = validate_scoped_contract_files(tmp_path, {"pubspec.yaml"})
        assert len(problems) > 0

    def test_php_composer_placeholder_detected(self, tmp_path: Path):
        initialize_repository(tmp_path)
        (tmp_path / "composer.json").write_text('{"name": "your-vendor/your-package"}')
        run_git(tmp_path, "add", "--all")
        run_git(tmp_path, "commit", "-m", "php placeholder")

        from app.services.project_contracts import validate_scoped_contract_files
        problems = validate_scoped_contract_files(tmp_path, {"composer.json"})
        assert len(problems) > 0

    def test_ruby_gemspec_placeholder_detected(self, tmp_path: Path):
        initialize_repository(tmp_path)
        (tmp_path / "mygem.gemspec").write_text(
            'Gem::Specification.new do |s|\n  s.name = "your-gem"\nend\n'
        )
        run_git(tmp_path, "add", "--all")
        run_git(tmp_path, "commit", "-m", "ruby placeholder")

        from app.services.project_contracts import validate_scoped_contract_files
        problems = validate_scoped_contract_files(tmp_path, {"mygem.gemspec"})
        assert len(problems) > 0

    def test_dotnet_csproj_placeholder_detected(self, tmp_path: Path):
        initialize_repository(tmp_path)
        (tmp_path / "app.csproj").write_text(
            '<Project>\n  <RootNamespace>YourApp</RootNamespace>\n</Project>\n'
        )
        run_git(tmp_path, "add", "--all")
        run_git(tmp_path, "commit", "-m", "dotnet placeholder")

        from app.services.project_contracts import validate_scoped_contract_files
        problems = validate_scoped_contract_files(tmp_path, {"app.csproj"})
        assert len(problems) > 0


class TestMultiLanguageAutoFix:
    def test_fixes_python_pyproject_name(self, tmp_path: Path):
        initialize_repository(tmp_path)
        (tmp_path / "pyproject.toml").write_text('[project]\nname = "your-app"\n')
        run_git(tmp_path, "add", "--all")
        run_git(tmp_path, "commit", "-m", "python")

        client = FakePlaceholderClient()
        files = asyncio.run(auto_fix_placeholder_identities(
            tmp_path, ["pyproject.toml 包含占位模块、包名或仓库标识"], client
        ))
        assert len(files) == 1
        content = (tmp_path / "pyproject.toml").read_text()
        assert "your-app" not in content
        assert "autodemand" in content

    def test_fixes_rust_cargo_name(self, tmp_path: Path):
        initialize_repository(tmp_path)
        (tmp_path / "Cargo.toml").write_text('[package]\nname = "your-crate"\nversion = "0.1.0"\n')
        run_git(tmp_path, "add", "--all")
        run_git(tmp_path, "commit", "-m", "rust")

        client = FakePlaceholderClient()
        files = asyncio.run(auto_fix_placeholder_identities(
            tmp_path, ["Cargo.toml 包含占位模块、包名或仓库标识"], client
        ))
        assert len(files) == 1
        content = (tmp_path / "Cargo.toml").read_text()
        assert "your-crate" not in content
        assert "autodemand" in content

    def test_fixes_dart_pubspec_name(self, tmp_path: Path):
        initialize_repository(tmp_path)
        (tmp_path / "pubspec.yaml").write_text("name: your_app\n")
        run_git(tmp_path, "add", "--all")
        run_git(tmp_path, "commit", "-m", "dart")

        client = FakePlaceholderClient()
        files = asyncio.run(auto_fix_placeholder_identities(
            tmp_path, ["pubspec.yaml 包含占位模块、包名或仓库标识"], client
        ))
        assert len(files) == 1
        content = (tmp_path / "pubspec.yaml").read_text()
        assert "your_app" not in content
        assert "autodemand" in content

    def test_fixes_php_composer_name(self, tmp_path: Path):
        initialize_repository(tmp_path)
        (tmp_path / "composer.json").write_text('{"name": "your-vendor/your-package"}')
        run_git(tmp_path, "add", "--all")
        run_git(tmp_path, "commit", "-m", "php")

        client = FakePlaceholderClient()
        files = asyncio.run(auto_fix_placeholder_identities(
            tmp_path, ["composer.json 包含占位模块、包名或仓库标识"], client
        ))
        assert len(files) == 1
        content = (tmp_path / "composer.json").read_text()
        assert "your-vendor/your-package" not in content

    def test_fixes_ruby_gemspec_name(self, tmp_path: Path):
        initialize_repository(tmp_path)
        (tmp_path / "mygem.gemspec").write_text(
            'Gem::Specification.new do |s|\n  s.name = "your-gem"\nend\n'
        )
        run_git(tmp_path, "add", "--all")
        run_git(tmp_path, "commit", "-m", "ruby")

        client = FakePlaceholderClient()
        files = asyncio.run(auto_fix_placeholder_identities(
            tmp_path, ["mygem.gemspec 包含占位模块、包名或仓库标识"], client
        ))
        assert len(files) == 1
        content = (tmp_path / "mygem.gemspec").read_text()
        assert "your-gem" not in content
        assert "autodemand" in content

    def test_fixes_dotnet_csproj_namespace(self, tmp_path: Path):
        initialize_repository(tmp_path)
        (tmp_path / "app.csproj").write_text(
            '<Project>\n  <RootNamespace>YourApp</RootNamespace>\n</Project>\n'
        )
        run_git(tmp_path, "add", "--all")
        run_git(tmp_path, "commit", "-m", "dotnet")

        client = FakePlaceholderClient()
        files = asyncio.run(auto_fix_placeholder_identities(
            tmp_path, ["app.csproj 包含占位模块、包名或仓库标识"], client
        ))
        assert len(files) == 1
        content = (tmp_path / "app.csproj").read_text()
        assert "YourApp" not in content

    def test_python_setup_py_placeholder(self, tmp_path: Path):
        initialize_repository(tmp_path)
        (tmp_path / "setup.py").write_text(
            'from setuptools import setup\nsetup(name="your-package")\n'
        )
        run_git(tmp_path, "add", "--all")
        run_git(tmp_path, "commit", "-m", "python setup")

        client = FakePlaceholderClient()
        files = asyncio.run(auto_fix_placeholder_identities(
            tmp_path, ["setup.py 包含占位模块、包名或仓库标识"], client
        ))
        assert len(files) == 1
        content = (tmp_path / "setup.py").read_text()
        assert "your-package" not in content

    def test_ruby_gemfile_placeholder(self, tmp_path: Path):
        initialize_repository(tmp_path)
        (tmp_path / "Gemfile").write_text('source "https://rubygems.org"\ngem "your-rails"\n')
        run_git(tmp_path, "add", "--all")
        run_git(tmp_path, "commit", "-m", "ruby gemfile")

        client = FakePlaceholderClient()
        files = asyncio.run(auto_fix_placeholder_identities(
            tmp_path, ["Gemfile 包含占位模块、包名或仓库标识"], client
        ))
        assert len(files) == 1
        content = (tmp_path / "Gemfile").read_text()
        assert "your-rails" not in content
