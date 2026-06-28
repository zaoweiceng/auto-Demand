import asyncio
from pathlib import Path

from fastapi.testclient import TestClient

from app.db import SessionLocal
from app.main import (
    app,
    recover_interrupted_implementation_previews,
    recover_interrupted_implementations,
)
from app.models import (
    DesignEdge,
    DesignExpansionRun,
    DesignNode,
    DesignScope,
    DesignStatus,
    ImplementationBatch,
    ImplementationRun,
    Job,
    JobStatus,
    Project,
    ProjectBriefRevision,
    ProjectPlanRevision,
    RuntimeSession,
    SharedCapability,
    StartupConfig,
    TechnologyRoute,
)
from app.routers.designs import approve as approve_design
from app.routers.designs import child_generation_locks, generate_child_scope
from app.routers.runtime import run_runtime
from app.routers.workspace_features import create_expansion
from app.schemas import (
    ApprovalRequest,
    GenerateScopeRequest,
    ProjectInitializationPlan,
)
from app.services.capabilities import capability_details
from app.services.expansion import execute_expansion
from app.services.implementation import (
    _execute,
    execute_implementation,
)
from app.services.initialization import (
    create_initialization,
    execute_initialization,
)
from app.services.workspace import git_status, run_git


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


def test_new_project_creation_ignores_system_temporary_files(tmp_path: Path):
    target = tmp_path / "generated-project"
    target.mkdir()
    (target / ".DS_Store").write_text("finder metadata")
    (target / "Thumbs.db").write_text("windows thumbnail cache")
    (target / ".directory").write_text("linux folder metadata")

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/projects",
            json={
                "name": "Generated Project",
                "goal": "Validate the local project workflow",
                "path": str(target),
                "kind": "new",
            },
        )

    assert response.status_code == 200, response.text
    assert not (target / ".DS_Store").exists()
    assert not (target / "Thumbs.db").exists()
    assert not (target / ".directory").exists()
    assert ".DS_Store" in (target / ".gitignore").read_text()
    assert "Thumbs.db" in (target / ".gitignore").read_text()
    assert ".directory" in (target / ".gitignore").read_text()
    assert git_status(target)["dirty"] is False


def test_project_design_export_can_seed_new_project(db, tmp_path: Path):
    project = Project(
        name="日志平台",
        slug="log-platform",
        goal="集中查询日志",
        description="只包含设计信息",
        path=str(tmp_path / "source"),
        kind="new",
    )
    db.add(project)
    db.flush()
    db.add(
        ProjectBriefRevision(
            project_id=project.id,
            revision=1,
            content={"summary": "日志平台简报", "requirements": ["查询日志"]},
        )
    )
    db.add(
        ProjectPlanRevision(
            project_id=project.id,
            revision=1,
            content={"summary": "先设计后实现", "phases": []},
        )
    )
    db.add(
        TechnologyRoute(
            project_id=project.id,
            revision=1,
            status="approved",
            content={
                "summary": "使用 SQLite 保存日志",
                "items": [
                    {
                        "category": "database",
                        "name": "数据库",
                        "choice": "SQLite",
                        "purpose": "本地持久化",
                    }
                ],
            },
        )
    )
    db.add(
        SharedCapability(
            project_id=project.id,
            stable_key="capability:api:rpc",
            category="api",
            name="RPC 日志服务",
            summary="日志写入与查询",
            provider="design",
            status="ready",
            implementation_status="planned",
            instructions={"signature": "WriteLog(entry)"},
        )
    )
    root = DesignScope(
        project_id=project.id,
        name="日志平台",
        status=DesignStatus.approved,
        revision=1,
    )
    db.add(root)
    db.flush()
    layer = DesignNode(
        scope_id=root.id,
        node_key="service_layer",
        kind="system",
        label="业务服务层",
        description="承载日志业务能力",
        details={"architecture_role": "layer", "architecture_layer": "backend"},
        position={"x": 80, "y": 80},
        has_children=True,
    )
    module = DesignNode(
        scope_id=root.id,
        node_key="log_query_service",
        kind="service",
        label="日志查询服务",
        description="提供日志查询",
        details={"architecture_role": "module", "architecture_layer": "backend"},
        position={"x": 48, "y": 122},
        parent_node_id="service_layer",
        has_children=True,
    )
    root.nodes.extend([layer, module])
    db.flush()
    child = DesignScope(
        project_id=project.id,
        parent_scope_id=root.id,
        source_node_id=layer.id,
        name="业务服务层",
        depth=1,
        status=DesignStatus.awaiting_approval,
    )
    db.add(child)
    db.flush()
    child.nodes.append(
        DesignNode(
            node_key="log_query_service",
            kind="service",
            label="日志查询服务",
            description="继承层内模块",
            details={"architecture_role": "module"},
            position={"x": 80, "y": 100},
            has_children=True,
        )
    )
    root.edges.append(
        DesignEdge(source_node_key="service_layer", target_node_key="log_query_service")
    )
    db.commit()

    with TestClient(app) as client:
        exported = client.get(f"/api/v1/projects/{project.id}/design-export")
        assert exported.status_code == 200, exported.text
        payload = exported.json()
        assert "files" not in payload
        assert payload["technology"]["summary"] == "使用 SQLite 保存日志"
        response = client.post(
            "/api/v1/projects",
            json={
                "name": "导入的日志平台",
                "goal": "复用设计",
                "description": "从 JSON 导入",
                "path": str(tmp_path / "imported"),
                "kind": "new",
                "design_import": payload,
            },
        )
        assert response.status_code == 200, response.text
        imported = response.json()
        scopes = client.get(f"/api/v1/projects/{imported['id']}/scopes")
        technology = client.get(f"/api/v1/projects/{imported['id']}/technology")
        capabilities = client.get(f"/api/v1/projects/{imported['id']}/capabilities")

    assert [scope["name"] for scope in scopes.json()] == ["日志平台", "业务服务层"]
    assert technology.json()["content"]["items"][0]["choice"] == "SQLite"
    assert capabilities.json()[0]["name"] == "RPC 日志服务"


def test_restart_interruption_becomes_retryable_and_unlocks_scope(
    monkeypatch,
    db,
    tmp_path: Path,
):
    monkeypatch.setattr("app.routers.implementations.launch", lambda run_id: None)
    project = Project(
        name="Restart Recovery",
        slug="restart-recovery",
        goal="Recover interrupted implementation",
        path=str(tmp_path),
        kind="existing",
    )
    db.add(project)
    db.flush()
    scope = DesignScope(
        project_id=project.id,
        name="Data Layer",
        status=DesignStatus.implementing,
    )
    db.add(scope)
    db.flush()
    job = Job(
        project_id=project.id,
        kind="implementation",
        status=JobStatus.running,
        progress=40,
        message="文件已写入隔离工作区",
        result={},
    )
    db.add(job)
    db.flush()
    run = ImplementationRun(
        project_id=project.id,
        scope_id=scope.id,
        job_id=job.id,
        status=JobStatus.running,
        stage="writing",
        attempts=5,
        plan={
            "summary": "Implement data layer",
            "files": [],
            "commands": [],
            "tests": [],
        },
        summary="Implement data layer",
    )
    db.add(run)
    db.commit()

    recover_interrupted_implementations(db)
    db.commit()
    db.refresh(run)
    db.refresh(scope)
    db.refresh(job)

    assert run.status == JobStatus.interrupted
    assert run.stage == "failed"
    assert scope.status == DesignStatus.approved
    assert job.status == JobStatus.interrupted
    assert job.result["preflight"] == "application_restart"

    with TestClient(app) as client:
        response = client.post(f"/api/v1/implementations/{run.id}/retry")

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "queued"
    assert response.json()["attempts"] == 0


def test_restart_interrupted_preview_becomes_retryable_batch(monkeypatch, db, tmp_path: Path):
    monkeypatch.setattr(
        "app.routers.implementations.asyncio.create_task",
        lambda coro: coro.close(),
    )
    project = Project(
        name="Preview Restart Recovery",
        slug="preview-restart-recovery",
        goal="Recover interrupted preview generation",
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
    db.add(scope)
    db.flush()
    batch = ImplementationBatch(
        project_id=project.id,
        root_scope_id=scope.id,
        status="planning",
        design_snapshot={"scopes": [{"scope_id": scope.id, "name": scope.name}]},
        impact_analysis={"summary": "正在生成递归实现计划", "affected": []},
    )
    db.add(batch)
    db.flush()
    job = Job(
        project_id=project.id,
        kind="implementation_preview",
        status=JobStatus.running,
        progress=40,
        message="正在生成计划",
        result={"batch_id": batch.id, "scope_id": scope.id},
    )
    db.add(job)
    db.commit()

    recover_interrupted_implementation_previews(db)
    db.commit()
    db.refresh(batch)
    db.refresh(job)

    assert batch.status == "failed"
    assert "应用重启导致任务中断" in batch.impact_analysis["summary"]
    assert job.status == JobStatus.interrupted
    assert "重试生成" in job.message

    with TestClient(app) as client:
        response = client.post(
            f"/api/v1/implementation-batches/{batch.id}/retry-preview",
            json={"instruction": "按中断前上下文重新生成"},
        )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "planning"


def test_implemented_scope_edit_becomes_incremental_change(db, tmp_path: Path):
    project = Project(
        name="Incremental Edit",
        slug="incremental-edit",
        goal="Edit an implemented module",
        path=str(tmp_path),
        kind="existing",
    )
    db.add(project)
    db.flush()
    scope = DesignScope(
        project_id=project.id,
        name="Implemented Module",
        status=DesignStatus.implemented,
        revision=2,
        implementation_status="up_to_date",
        implemented_revision=2,
    )
    db.add(scope)
    db.commit()

    with TestClient(app) as client:
        response = client.put(
            f"/api/v1/scopes/{scope.id}",
            json={
                "nodes": [],
                "edges": [],
                "reason": "新增导出功能",
            },
        )

    assert response.status_code == 200, response.text
    payload = response.json()["scope"]
    assert payload["status"] == "awaiting_approval"
    assert payload["revision"] == 3
    assert payload["implementation_status"] == "changes_pending"
    assert payload["implemented_revision"] == 2


def test_existing_project_starts_repository_analysis_without_manual_goal(
    monkeypatch,
    tmp_path: Path,
):
    target = tmp_path / "imported-project"
    target.mkdir()
    (target / "main.py").write_text("def main():\n    return 'ready'\n")
    launched: list[str] = []
    monkeypatch.setattr(
        "app.routers.projects.launch_repository_analysis",
        lambda run_id: launched.append(run_id),
    )

    with TestClient(app) as client:
        response = client.post(
            "/api/v1/projects",
            json={
                "name": "Imported Project",
                "path": str(target),
                "kind": "existing",
                "share_repository_context": True,
            },
        )
        assert response.status_code == 200, response.text
        project = response.json()
        assert project["goal"] == ""

        analysis = client.get(f"/api/v1/projects/{project['id']}/repository-analysis")
        assert analysis.status_code == 200, analysis.text
        assert analysis.json()["status"] == "queued"
        assert launched == [analysis.json()["id"]]


def test_new_project_still_requires_goal(tmp_path: Path):
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/projects",
            json={
                "name": "Missing Goal",
                "path": str(tmp_path / "missing-goal"),
                "kind": "new",
            },
        )
    assert response.status_code == 422


def test_health_and_settings_are_local():
    with TestClient(app) as client:
        assert client.get("/api/health").json() == {"status": "ok"}
        settings = client.get("/api/v1/settings")
        assert settings.status_code == 200
        payload = settings.json()
        assert payload["data_dir"]
        assert payload["default_projects_root"]


def test_legacy_single_scope_implementation_endpoints_are_removed():
    with TestClient(app) as client:
        assert client.post(
            "/api/v1/implementations/preview",
            json={"scope_id": "legacy"},
        ).status_code in {404, 405}
        assert client.post(
            "/api/v1/implementations/approve",
            json={"run_id": "legacy"},
        ).status_code in {404, 405}
        assert client.get("/api/v1/scopes/legacy/implementation-plan").status_code in {404, 405}


def test_project_technology_shared_catalog_and_startup_detection(tmp_path: Path):
    target = tmp_path / "workspace-project"
    target.mkdir()
    (target / "package.json").write_text(
        '{"scripts":{"dev":"vite"},"dependencies":{"vite":"latest"}}'
    )
    (target / "shared.ts").write_text(
        "export interface User { id: string }\nexport function loadUser(id: string) { return id }\n"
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
        approved = client.post(f"/api/v1/projects/{project_id}/technology/approve")
        assert approved.json()["status"] == "approved"

        shared = client.get(f"/api/v1/projects/{project_id}/capabilities")
        assert shared.status_code == 200, shared.text
        assert {item["name"] for item in shared.json()} >= {"User", "loadUser"}

        configs = client.get(f"/api/v1/projects/{project_id}/startup-configs")
        assert configs.status_code == 200, configs.text
        assert configs.json()[0]["command"] == "pnpm dev"


def test_capability_endpoint_rejects_semantic_duplicates(db, tmp_path: Path):
    project = Project(
        name="Duplicate Catalog",
        slug="duplicate-catalog",
        goal="Clean duplicate entries",
        path=str(tmp_path),
        scan_summary={"files": []},
    )
    db.add(project)
    db.commit()

    with TestClient(app) as client:
        payload = {
            "category": "interface",
            "name": "管理后台",
            "summary": "提供给管理员使用的 Web 界面。",
            "instructions": {"signature": "", "extras": {}},
        }
        first = client.post(
            f"/api/v1/projects/{project.id}/capabilities",
            json=payload,
        )
        duplicate = client.post(
            f"/api/v1/projects/{project.id}/capabilities",
            json=payload,
        )

    assert first.status_code == 200, first.text
    assert duplicate.status_code == 409
    assert db.query(SharedCapability).count() == 1


def test_external_grpc_resource_is_available_as_project_constraint(db, tmp_path: Path):
    project = Project(
        name="gRPC Project",
        slug="grpc-project",
        goal="Call an external billing service",
        path=str(tmp_path),
        scan_summary={"files": []},
    )
    db.add(project)
    db.commit()

    with TestClient(app) as client:
        response = client.post(
            f"/api/v1/projects/{project.id}/capabilities",
            json={
                "category": "external_grpc",
                "name": "计费服务",
                "summary": "计算订单应付金额",
                "provider": "Billing Platform",
                "source": "manual",
                "implementation_status": "implemented",
                "instructions": {
                    "location": "dns:///billing.example.com:443",
                    "authentication": "Bearer metadata",
                    "credential_ref": "BILLING_GRPC_TOKEN",
                    "input_example": '{"order_id":"order-1"}',
                    "output_schema": '{"total":"decimal"}',
                    "call_instructions": "创建 TLS Channel，附加凭据，设置 5 秒 deadline 后调用。",
                    "extras": {
                        "protocol": "gRPC over HTTP/2 TLS",
                        "grpc_service": "billing.v1.BillingService",
                        "grpc_method": "CalculateTotal",
                        "call_type": "unary",
                        "proto_contract": "rpc CalculateTotal(Request) returns (Response);",
                    },
                },
            },
        )
    assert response.status_code == 200, response.text

    stored = db.query(SharedCapability).one()
    context = capability_details(db, project.id, [stored.stable_key])
    assert context[0]["category"] == "external_grpc"
    assert context[0]["instructions"]["extras"]["grpc_method"] == "CalculateTotal"
    assert context[0]["instructions"]["credential_ref"] == "BILLING_GRPC_TOKEN"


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


def test_failed_expansion_can_raise_limits_and_retry(monkeypatch, db, tmp_path: Path):
    launched: list[str] = []
    monkeypatch.setattr(
        "app.routers.workspace_features.launch_expansion",
        lambda run_id: launched.append(run_id),
    )
    project = Project(
        name="Deep Project",
        slug="deep-project",
        goal="Design a deep architecture",
        path=str(tmp_path),
    )
    db.add(project)
    db.flush()
    scope = DesignScope(
        project_id=project.id,
        name="项目",
        status=DesignStatus.approved,
    )
    db.add(scope)
    db.flush()
    job = Job(
        project_id=project.id,
        kind="design_expansion",
        status=JobStatus.failed,
        progress=100,
        message="递归设计完成，但有分支需要重试",
        error="超过最大递归深度 6",
    )
    db.add(job)
    db.flush()
    run = DesignExpansionRun(
        project_id=project.id,
        root_scope_id=scope.id,
        job_id=job.id,
        status=JobStatus.failed,
        max_depth=6,
        node_limit=120,
        failed_branches=[
            {
                "scope_id": scope.id,
                "node_key": "deep_module",
                "label": "深层模块",
                "error": "超过最大递归深度 6",
            }
        ],
    )
    db.add(run)
    db.commit()

    with TestClient(app) as client:
        response = client.post(
            f"/api/v1/expansions/{run.id}/retry",
            json={"max_depth": 48, "node_limit": 2000},
        )

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["status"] == "queued"
    assert payload["max_depth"] == 48
    assert payload["node_limit"] == 2000
    assert payload["failed_branches"] == []
    assert launched == [run.id]


def test_non_root_expansion_persists_auto_approval(monkeypatch, db, tmp_path: Path):
    launched: list[str] = []
    monkeypatch.setattr(
        "app.routers.workspace_features.launch_expansion",
        lambda run_id: launched.append(run_id),
    )
    project = Project(
        name="Branch Project",
        slug="branch-project",
        goal="Confirm one branch",
        path=str(tmp_path),
    )
    db.add(project)
    db.flush()
    scope = DesignScope(
        project_id=project.id,
        name="服务层",
        depth=1,
        status=DesignStatus.approved,
    )
    db.add(scope)
    db.commit()

    run = create_expansion(db, scope, auto_approve_descendants=True)

    assert run.auto_approve_descendants is True
    assert launched == [run.id]


def test_confirming_root_design_auto_approves_recursive_descendants(
    monkeypatch,
    db,
    tmp_path: Path,
):
    calls: list[bool] = []
    project = Project(
        name="Recursive Approval",
        slug="recursive-approval",
        goal="Approve generated descendants",
        path=str(tmp_path),
    )
    db.add(project)
    db.flush()
    db.add(
        TechnologyRoute(
            project_id=project.id,
            revision=1,
            status="approved",
            content={"summary": "Python", "items": []},
        )
    )
    scope = DesignScope(
        project_id=project.id,
        name="项目",
        status=DesignStatus.awaiting_approval,
    )
    db.add(scope)
    db.commit()

    monkeypatch.setattr(
        "app.routers.designs.create_expansion",
        lambda db, scope, auto_approve_descendants=False: calls.append(auto_approve_descendants),
    )

    asyncio.run(approve_design(scope.id, ApprovalRequest(recursive=True), db))

    assert calls == [True]


def test_successful_root_expansion_starts_project_initialization(
    monkeypatch,
    db,
    tmp_path: Path,
):
    created: list[tuple[str, str]] = []
    launched: list[str] = []

    class Initialization:
        id = "initialization-run"

    def fake_create_initialization(db, project, root):
        created.append((project.id, root.id))
        return Initialization()

    monkeypatch.setattr(
        "app.services.expansion.create_initialization",
        fake_create_initialization,
    )
    monkeypatch.setattr(
        "app.services.expansion.launch_initialization",
        lambda run_id: launched.append(run_id),
    )
    project = Project(
        name="Expandable Project",
        slug="expandable-project",
        goal="Initialize after recursive design",
        path=str(tmp_path),
        kind="new",
    )
    db.add(project)
    db.flush()
    root = DesignScope(
        project_id=project.id,
        name="项目",
        status=DesignStatus.approved,
    )
    db.add(root)
    db.flush()
    job = Job(
        project_id=project.id,
        kind="design_expansion",
        status=JobStatus.queued,
    )
    db.add(job)
    db.flush()
    run = DesignExpansionRun(
        project_id=project.id,
        root_scope_id=root.id,
        job_id=job.id,
        status=JobStatus.queued,
    )
    db.add(run)
    db.commit()

    asyncio.run(execute_expansion(run.id))

    assert created == [(project.id, root.id)]
    assert launched == ["initialization-run"]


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


def test_concurrent_child_generation_reuses_existing_scope(monkeypatch, tmp_path: Path):
    child_generation_locks.clear()
    calls = 0

    async def fake_generate_scope(
        db,
        project,
        parent,
        source_node,
        *,
        allow_unapproved_parent=False,
    ):
        del allow_unapproved_parent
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
            "files": [{"path": "src/app.js", "action": "create", "content": "console.log('ok')"}],
            "validation": {
                "mode": "component",
                "commands": [{"command": "test -f missing.txt"}],
            },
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
    assert run.stage == "failed"
    assert scope.status == DesignStatus.approved
    assert job
    assert job.result["failed_command"] == "git status --porcelain"
    assert "manual-change.txt" in job.result["command_output"]


def test_project_initialization_is_idempotent_and_committed(db, tmp_path: Path):
    run_git(tmp_path, "init")
    (tmp_path / ".DS_Store").write_text("finder metadata")
    (tmp_path / "Desktop.ini").write_text("windows folder metadata")
    (tmp_path / "notes.txt~").write_text("editor backup")
    project = Project(
        name="Initialized Project",
        slug="initialized-project",
        goal="Create a clean project skeleton",
        path=str(tmp_path),
        kind="new",
    )
    db.add(project)
    db.flush()
    db.add(
        TechnologyRoute(
            project_id=project.id,
            revision=1,
            status="approved",
            content={"summary": "Python", "items": []},
        )
    )
    root = DesignScope(
        project_id=project.id,
        name="项目",
        status=DesignStatus.approved,
    )
    db.add(root)
    db.commit()

    run = create_initialization(db, project, root)
    run.plan = ProjectInitializationPlan(
        summary="Initialize project",
        files=[
            {
                "path": "README.md",
                "action": "create",
                "content": "# Initialized Project\n",
            },
            {
                "path": "src/.gitkeep",
                "action": "create",
                "content": "",
            },
        ],
    ).model_dump()
    db.commit()

    asyncio.run(execute_initialization(run.id))
    db.refresh(run)

    assert run.status == JobStatus.completed
    assert run.commit_sha
    assert not (tmp_path / ".DS_Store").exists()
    assert not (tmp_path / "Desktop.ini").exists()
    assert not (tmp_path / "notes.txt~").exists()
    assert ".DS_Store" in (tmp_path / ".gitignore").read_text()
    assert "Desktop.ini" in (tmp_path / ".gitignore").read_text()
    assert "*~" in (tmp_path / ".gitignore").read_text()
    assert (tmp_path / "README.md").read_text() == "# Initialized Project\n"
    assert (tmp_path / "src" / ".gitkeep").is_file()
    assert git_status(tmp_path)["dirty"] is False
    assert create_initialization(db, project, root).id == run.id


def test_first_implementation_initializes_and_failure_does_not_dirty_main(
    monkeypatch,
    db,
    tmp_path: Path,
):
    async def fake_initialization_plan(db, project):
        return ProjectInitializationPlan(
            summary="Initialize project",
            files=[
                {
                    "path": "README.md",
                    "action": "create",
                    "content": "# Worktree Project\n",
                },
                {
                    "path": "src/.gitkeep",
                    "action": "create",
                    "content": "",
                },
            ],
        )

    monkeypatch.setattr(
        "app.services.initialization.generate_initialization_plan",
        fake_initialization_plan,
    )
    project = Project(
        name="Worktree Project",
        slug="worktree-project",
        goal="Keep failed implementations isolated",
        path=str(tmp_path),
        kind="new",
    )
    db.add(project)
    db.flush()
    db.add(
        TechnologyRoute(
            project_id=project.id,
            revision=1,
            status="approved",
            content={"summary": "Python", "items": []},
        )
    )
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
        plan={
            "summary": "Fail validation",
            "files": [
                {
                    "path": "src/component.py",
                    "action": "create",
                    "content": "VALUE = 1\n",
                }
            ],
            "validation": {
                "mode": "component",
                "commands": [{"command": "test -f missing.txt"}],
            },
        },
        summary="Fail validation",
    )
    db.add(run)
    db.commit()

    asyncio.run(execute_implementation(run.id))
    db.refresh(run)

    assert run.status == JobStatus.interrupted
    assert run.stage == "waiting_solution"
    assert (tmp_path / "README.md").is_file()
    assert not (tmp_path / "src" / "component.py").exists()
    assert git_status(tmp_path)["dirty"] is False
