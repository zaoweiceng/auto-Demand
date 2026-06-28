import asyncio

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.main import app
from app.models import (
    ActionRequest,
    CapabilityCandidate,
    ChangeSetPlanRevision,
    DesignNode,
    DesignScope,
    DesignStatus,
    ImplementationBatch,
    Project,
    ProjectActionRun,
    ProjectChangeSet,
    SharedCapability,
    SharedCapabilityRevision,
)
from app.routers.change_sets import checkout_change_set_plan
from app.routers.implementations import (
    approve_implementation_batch,
    save_change_set_plan_revision,
)
from app.routers.workspace_features import sync_capabilities_from_repository
from app.schemas import (
    ArchitecturePayload,
    CapabilityChange,
    CapabilityExtraction,
    CapabilitySelection,
    EdgePayload,
    ExtractedCapability,
    NodePayload,
    SharedCapabilityWrite,
)
from app.services.action_requests import execute_action_request
from app.services.capabilities import apply_capability_changes, select_capabilities
from app.services.change_sets import (
    apply_design_snapshot,
    checkout_change_set,
    create_change_set_preview,
    expand_recursive_changes,
)


class SelectingClient:
    def __init__(self, selected_key: str):
        self.selected_key = selected_key
        self.prompts: list[str] = []

    async def complete_json(
        self,
        *,
        system: str,
        prompt: str,
        schema: type[BaseModel],
        retries: int = 2,
    ) -> BaseModel:
        self.prompts.append(prompt)
        assert schema is CapabilitySelection
        return CapabilitySelection(stable_keys=[self.selected_key, "invalid"], reason="需要")


def make_project(db, tmp_path) -> tuple[Project, DesignScope]:
    project = Project(
        name="版本项目",
        slug="version-project",
        goal="验证版本树",
        path=str(tmp_path),
    )
    scope = DesignScope(project=project, name="根组件")
    scope.nodes.append(
        DesignNode(
            node_key="existing",
            kind="component",
            label="现有模块",
            description="保留",
            details={},
            position={"x": 0, "y": 0},
            has_children=True,
        )
    )
    db.add(project)
    db.add(scope)
    db.commit()
    return project, scope


def test_capability_selection_only_discloses_selected_instructions(db, tmp_path):
    project, _ = make_project(db, tmp_path)
    selected = SharedCapability(
        project_id=project.id,
        stable_key="capability:external_api:selected",
        category="external_api",
        name="订单 API",
        summary="读取订单",
        provider="Orders",
        status="ready",
        instructions={
            "location": "https://private.example/orders",
            "call_instructions": "发送 GET 请求",
        },
    )
    blocked = SharedCapability(
        project_id=project.id,
        stable_key="capability:external_api:blocked",
        category="external_api",
        name="待审核 API",
        summary="不可使用",
        status="needs_review",
        instructions={
            "location": "https://blocked.example",
            "call_instructions": "不要披露",
        },
    )
    db.add_all([selected, blocked])
    db.commit()
    client = SelectingClient(selected.stable_key)

    details = asyncio.run(select_capabilities(db, project.id, "实现订单组件", client=client))

    assert "https://private.example/orders" not in client.prompts[0]
    assert "https://blocked.example" not in client.prompts[0]
    assert details[0]["stable_key"] == selected.stable_key
    assert details[0]["instructions"]["location"] == "https://private.example/orders"


def test_contract_action_updates_capability_with_revision(db, tmp_path):
    project, _ = make_project(db, tmp_path)
    capability = SharedCapability(
        project_id=project.id,
        stable_key="capability:interface:logs",
        category="interface",
        name="LogService",
        summary="旧接口",
        provider="日志模块",
        status="ready",
        instructions={"signature": "QueryLogs()"},
    )
    action = ProjectActionRun(
        project_id=project.id,
        action_type="contract_repair",
        instruction="同步真实接口",
        plan={},
    )
    db.add_all([capability, action])
    db.commit()

    apply_capability_changes(
        db,
        action,
        [
            CapabilityChange(
                action="update",
                stable_key=capability.stable_key,
                capability=SharedCapabilityWrite(
                    category="interface",
                    name="LogService",
                    summary="真实接口",
                    provider="日志模块",
                    status="ready",
                    instructions={"signature": "QueryLogs(QueryFilter) ([]Log, error)"},
                ),
                reason="源码调用点确认了完整签名",
                affected_consumers=["handler"],
            )
        ],
        "abc123",
    )
    db.commit()

    db.refresh(capability)
    revision = db.query(SharedCapabilityRevision).one()
    assert capability.instructions["signature"].startswith("QueryLogs(QueryFilter)")
    assert revision.before["summary"] == "旧接口"
    assert revision.after["summary"] == "真实接口"
    assert revision.commit_sha == "abc123"


def test_go_repository_sync_merges_duplicate_planned_capabilities(db, tmp_path):
    project, _ = make_project(db, tmp_path)
    source = tmp_path / "backend/internal/handler/http_handler.go"
    source.parent.mkdir(parents=True)
    source.write_text(
        """
package handler
func QueryLogsHTTPHandler() {}
"""
    )
    project.scan_summary = {"files": ["backend/internal/handler/http_handler.go"]}
    db.add_all(
        [
            SharedCapability(
                project_id=project.id,
                stable_key="capability:function:query-a",
                category="function",
                name="查询日志处理函数",
                summary="处理 HTTP GET /api/logs 请求",
                provider="HTTP API",
                source="design",
                status="ready",
                implementation_status="planned",
                instructions={"signature": ""},
            ),
            SharedCapability(
                project_id=project.id,
                stable_key="capability:function:query-b",
                category="function",
                name="查询日志处理器",
                summary="处理 GET /api/logs 请求",
                provider="HTTP API",
                source="design",
                status="ready",
                implementation_status="planned",
                instructions={"signature": ""},
            ),
        ]
    )
    db.commit()

    sync_capabilities_from_repository(db, project)

    matches = [
        item
        for item in db.query(SharedCapability).all()
        if "QueryLogsHTTPHandler" in str(item.instructions) or "查询日志" in item.name
    ]
    assert len(matches) == 1
    assert matches[0].implementation_status == "implemented"
    assert matches[0].source == "repository"


def test_change_set_checkout_and_historical_edit_create_branch(db, tmp_path):
    project, scope = make_project(db, tmp_path)
    first = create_change_set_preview(
        db,
        project,
        scope,
        nodes=[
            NodePayload(
                key="existing",
                kind="component",
                label="现有模块",
                description="保留",
                has_children=True,
            ),
            NodePayload(
                key="added-a",
                kind="component",
                label="新增 A",
                has_children=True,
            ),
        ],
        edges=[],
        viewport=None,
        instruction="新增 A",
        source="canvas",
    )
    baseline_id = first.parent_id
    apply_design_snapshot(db, project, first)
    assert {node.node_key for node in scope.nodes} == {"existing", "added-a"}

    baseline = db.get(type(first), baseline_id)
    checkout_change_set(db, project, baseline)
    db.refresh(scope)
    assert {node.node_key for node in scope.nodes} == {"existing"}

    branch = create_change_set_preview(
        db,
        project,
        scope,
        nodes=[
            NodePayload(
                key="existing",
                kind="component",
                label="现有模块",
                description="保留",
                has_children=True,
            ),
            NodePayload(
                key="added-b",
                kind="component",
                label="新增 B",
                has_children=True,
            ),
        ],
        edges=[EdgePayload(source="existing", target="added-b")],
        viewport=None,
        instruction="新增 B",
        source="canvas",
    )
    assert branch.parent_id == baseline_id
    assert branch.id != first.id


def test_natural_language_change_requires_explicit_delete_instruction(db, tmp_path):
    project, scope = make_project(db, tmp_path)
    with pytest.raises(ValueError, match="未明确要求删除"):
        create_change_set_preview(
            db,
            project,
            scope,
            nodes=[],
            edges=[],
            viewport=None,
            instruction="优化当前模块",
            source="natural_language",
        )


def test_recursive_change_preserves_unaffected_child(db, tmp_path, monkeypatch):
    project, scope = make_project(db, tmp_path)
    child = DesignScope(
        project_id=project.id,
        parent_scope_id=scope.id,
        name="子组件",
        depth=1,
        status=DesignStatus.approved,
    )
    child.nodes.append(
        DesignNode(
            node_key="child-node",
            kind="component",
            label="子节点",
            description="无需变化",
            details={},
            position={"x": 10, "y": 20},
            has_children=False,
        )
    )
    db.add(child)
    db.commit()
    change_set = create_change_set_preview(
        db,
        project,
        scope,
        nodes=[
            NodePayload(
                key="existing",
                kind="component",
                label="现有模块",
                description="保留并补充说明",
                has_children=True,
            )
        ],
        edges=[],
        viewport=None,
        instruction="补充说明",
        source="canvas",
    )

    async def unchanged(*args, **kwargs):
        return ArchitecturePayload(
            name="子组件",
            summary="无需修改",
            nodes=[
                NodePayload(
                    key="child-node",
                    kind="component",
                    label="子节点",
                    description="无需变化",
                    position={"x": 999, "y": 999},
                    has_children=False,
                )
            ],
            edges=[],
        )

    monkeypatch.setattr("app.services.change_sets.redesign_scope", unchanged)
    asyncio.run(expand_recursive_changes(db, project, change_set))
    child_snapshot = next(
        item for item in change_set.design_snapshot["scopes"] if item["id"] == child.id
    )
    assert child_snapshot["status"] == "approved"
    assert child_snapshot["revision"] == child.revision
    assert child_snapshot["graph"]["nodes"][0]["position"] == {"x": 10, "y": 20}


def test_old_change_set_implementation_plan_cannot_execute(db, tmp_path):
    project, scope = make_project(db, tmp_path)
    current = ProjectChangeSet(
        project_id=project.id,
        source="baseline",
        summary="当前版本",
        status="applied",
        impact_analysis={},
        design_snapshot={},
    )
    old = ProjectChangeSet(
        project_id=project.id,
        source="canvas",
        summary="旧版本",
        status="applied",
        impact_analysis={},
        design_snapshot={},
    )
    db.add_all([current, old])
    db.flush()
    project.current_change_set_id = current.id
    batch = ImplementationBatch(
        project_id=project.id,
        root_scope_id=scope.id,
        status="draft",
        design_snapshot={},
        impact_analysis={},
        change_set_id=old.id,
    )
    db.add(batch)
    db.commit()

    with pytest.raises(HTTPException, match="旧版本"):
        asyncio.run(approve_implementation_batch(batch.id, db))


def test_project_creation_atomically_writes_capabilities(
    db,
    tmp_path,
    monkeypatch,
):
    monkeypatch.setattr("app.routers.projects.launch_action_request", lambda _: None)
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/projects",
            json={
                "name": "Capability Project",
                "goal": "Use an external API",
                "path": str(tmp_path / "capability-project"),
                "capabilities": [
                    {
                        "category": "external_api",
                        "name": "Orders",
                        "summary": "Read orders",
                        "instructions": {
                            "location": "https://api.example/orders",
                            "call_instructions": "GET /orders",
                            "extras": {},
                        },
                    }
                ],
            },
        )
    assert response.status_code == 200, response.text
    project_id = response.json()["id"]
    stored = db.query(SharedCapability).filter_by(project_id=project_id).one()
    assert stored.name == "Orders"
    assert stored.instructions["location"] == "https://api.example/orders"


def test_duplicate_creation_capabilities_roll_back_project(db, tmp_path, monkeypatch):
    monkeypatch.setattr("app.routers.projects.launch_action_request", lambda _: None)
    capability = {
        "category": "external_api",
        "name": "Orders",
        "instructions": {
            "location": "https://api.example/orders",
            "call_instructions": "GET /orders",
            "extras": {},
        },
    }
    with TestClient(app) as client:
        response = client.post(
            "/api/v1/projects",
            json={
                "name": "Duplicate Capability Project",
                "goal": "Use an external API",
                "path": str(tmp_path / "duplicate-capability-project"),
                "capabilities": [capability, capability],
            },
        )
    assert response.status_code == 409
    assert db.query(Project).filter_by(name="Duplicate Capability Project").count() == 0


def test_capability_extraction_action_creates_review_candidates(
    db,
    tmp_path,
    monkeypatch,
):
    project, _ = make_project(db, tmp_path)
    action = ActionRequest(
        project_id=project.id,
        action_type="capability_extraction",
        target_type="project",
        target_id=project.id,
        idempotency_key="extract",
        payload={},
    )
    db.add(action)
    db.commit()

    class ExtractionClient:
        def __init__(self, provider):
            pass

        async def complete_json(self, **kwargs):
            return CapabilityExtraction(
                candidates=[
                    ExtractedCapability(
                        category="external_api",
                        name="Payments",
                        summary="Charge a payment",
                        instructions={
                            "location": "https://payments.example/charge",
                            "call_instructions": "POST /charge",
                        },
                        rationale="项目目标明确要求支付",
                    )
                ]
            )

    monkeypatch.setattr("app.services.design.active_provider", lambda db: object())
    monkeypatch.setattr("app.services.llm.OpenAICompatibleClient", ExtractionClient)
    asyncio.run(execute_action_request(action.id))
    candidate = db.query(CapabilityCandidate).one()
    assert candidate.name == "Payments"
    assert candidate.status == "pending"


def test_incomplete_candidate_can_be_accepted_for_later_review(db, tmp_path):
    project = Project(
        name="Candidate Review",
        slug="candidate-review",
        goal="Review shared capabilities",
        path=str(tmp_path),
        kind="new",
    )
    db.add(project)
    db.flush()
    candidate = CapabilityCandidate(
        project_id=project.id,
        category="external_grpc",
        name="日志 RPC",
        summary="日志写入与查询 RPC",
        provider="external",
        instructions={},
        status="pending",
    )
    db.add(candidate)
    db.commit()

    with TestClient(app) as client:
        response = client.post(
            f"/api/v1/capability-candidates/{candidate.id}/accept",
            json={
                "category": "external_grpc",
                "name": "日志 RPC",
                "summary": "日志写入与查询 RPC",
                "provider": "external",
                "source": "extracted",
                "status": "needs_review",
                "implementation_status": "planned",
                "instructions": {},
            },
        )

    assert response.status_code == 200, response.text
    assert response.json()["status"] == "needs_review"
    db.refresh(candidate)
    assert candidate.status == "accepted"


def test_candidate_accept_normalizes_display_category_label(db, tmp_path):
    project = Project(
        name="Candidate Category",
        slug="candidate-category",
        goal="Review shared capabilities",
        path=str(tmp_path),
        kind="new",
    )
    db.add(project)
    db.flush()
    candidate = CapabilityCandidate(
        project_id=project.id,
        category="API",
        name="RPC 日志服务",
        summary="日志写入与查询 RPC",
        provider="external",
        instructions={},
        status="pending",
    )
    db.add(candidate)
    db.commit()

    with TestClient(app) as client:
        response = client.post(
            f"/api/v1/capability-candidates/{candidate.id}/accept",
            json={
                "category": "API",
                "name": "RPC 日志服务",
                "summary": "日志写入与查询 RPC",
                "provider": "external",
                "source": "extracted",
                "status": "ready",
                "implementation_status": "planned",
                "instructions": {},
            },
        )

    assert response.status_code == 200, response.text
    assert response.json()["category"] == "api"
    db.refresh(candidate)
    assert candidate.status == "accepted"


def test_accepting_duplicate_candidate_returns_existing_capability(db, tmp_path):
    project = Project(
        name="Candidate Duplicate",
        slug="candidate-duplicate",
        goal="Reuse shared capabilities",
        path=str(tmp_path),
        kind="new",
    )
    db.add(project)
    db.flush()
    existing = SharedCapability(
        project_id=project.id,
        stable_key="capability:interface:existing",
        category="interface",
        name="日志接口",
        summary="日志接口",
        provider="design",
        status="ready",
        implementation_status="planned",
        instructions={"signature": "write(message: str) -> None"},
    )
    candidate = CapabilityCandidate(
        project_id=project.id,
        category="interface",
        name="日志接口",
        summary="日志接口",
        provider="design",
        instructions={"signature": "write(message: str) -> None"},
        status="pending",
    )
    db.add_all([existing, candidate])
    db.commit()

    with TestClient(app) as client:
        response = client.post(
            f"/api/v1/capability-candidates/{candidate.id}/accept",
        )

    assert response.status_code == 200, response.text
    assert response.json()["id"] == existing.id
    db.refresh(candidate)
    assert candidate.status == "accepted"


def test_implementation_plan_versions_branch_after_checkout(db, tmp_path):
    project, scope = make_project(db, tmp_path)
    change_set = ProjectChangeSet(
        project_id=project.id,
        source="baseline",
        summary="当前版本",
        status="applied",
        impact_analysis={},
        design_snapshot={},
    )
    db.add(change_set)
    db.flush()
    project.current_change_set_id = change_set.id
    batch = ImplementationBatch(
        project_id=project.id,
        root_scope_id=scope.id,
        status="draft",
        design_snapshot={},
        impact_analysis={},
        change_set_id=change_set.id,
    )
    db.add(batch)
    db.commit()

    save_change_set_plan_revision(db, batch, "first")
    first_id = change_set.current_plan_revision_id
    save_change_set_plan_revision(db, batch, "second")
    second_id = change_set.current_plan_revision_id
    assert first_id and second_id and first_id != second_id

    checkout_change_set_plan(first_id, db)
    db.refresh(change_set)
    assert change_set.current_plan_revision_id == first_id
    save_change_set_plan_revision(db, batch, "branch")
    db.refresh(change_set)
    branch = db.get(ChangeSetPlanRevision, change_set.current_plan_revision_id)
    assert branch.parent_id == first_id
    assert branch.id != second_id
