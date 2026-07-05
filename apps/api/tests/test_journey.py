from pathlib import Path

from fastapi.testclient import TestClient

from app.main import app
from app.models import (
    DesignScope,
    DesignStatus,
    ImplementationBatch,
    Project,
)
from app.services.execution_graph import build_execution_graph
from app.services.journey import build_project_journey
from app.services.readiness import compute_readiness
from app.services.user_decisions import build_user_decisions


def _create_project(client: TestClient, target: Path) -> dict:
    response = client.post(
        "/api/v1/projects",
        json={
            "name": "Journey Project",
            "goal": "Validate the journey cockpit backend",
            "description": "smoke test",
            "path": str(target),
            "kind": "new",
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_journey_returns_valid_structure(tmp_path: Path):
    with TestClient(app) as client:
        project = _create_project(client, tmp_path / "journey-project")
        response = client.get(f"/api/v1/projects/{project['id']}/journey")
        assert response.status_code == 200, response.text
        payload = response.json()
        assert payload["project_id"] == project["id"]
        assert payload["stage"] in {"project", "design", "planning", "execution"}
        assert payload["status"] in {
            "auto_advancing",
            "waiting_review",
            "waiting_approval",
            "blocked",
            "error",
            "idle",
        }
        readiness = payload["readiness"]
        assert readiness["project_readiness"] in {
            "bootstrapping",
            "context_ready",
            "design_active",
            "planning_ready",
            "execution_active",
        }
        assert readiness["execution_autonomy"] == "conservative"
        assert isinstance(payload["blocking_reasons"], list)
        assert isinstance(payload["recommended_actions"], list)
        assert isinstance(payload["pending_decisions"], list)
        assert "novice_summary" in payload["mode_hints"]


def test_user_decisions_returns_list(tmp_path: Path):
    with TestClient(app) as client:
        project = _create_project(client, tmp_path / "decisions-project")
        response = client.get(f"/api/v1/projects/{project['id']}/user-decisions")
        assert response.status_code == 200, response.text
        assert isinstance(response.json(), list)


def test_execution_graph_returns_nodes_edges_summary(tmp_path: Path):
    with TestClient(app) as client:
        project = _create_project(client, tmp_path / "graph-project")
        response = client.get(f"/api/v1/projects/{project['id']}/execution-graph")
        assert response.status_code == 200, response.text
        payload = response.json()
        assert isinstance(payload["nodes"], list)
        assert isinstance(payload["edges"], list)
        assert isinstance(payload["summary"], dict)


def test_journey_missing_project_returns_404():
    with TestClient(app) as client:
        assert client.get("/api/v1/projects/missing/journey").status_code == 404
        assert client.get("/api/v1/projects/missing/user-decisions").status_code == 404
        assert client.get("/api/v1/projects/missing/execution-graph").status_code == 404


def test_readiness_reflects_intake_and_design(db, tmp_path: Path):
    project = Project(
        name="Readiness",
        slug="readiness-project",
        goal="Check readiness derivation",
        path=str(tmp_path),
        kind="existing",
    )
    db.add(project)
    db.flush()
    # 无 intake / 无 scope → bootstrapping
    snapshot = compute_readiness(db, project)
    assert snapshot.project_readiness == "bootstrapping"

    root = DesignScope(
        project_id=project.id,
        name="项目",
        status=DesignStatus.approved,
    )
    db.add(root)
    db.commit()
    from app.models import ProjectBriefRevision

    db.add(
        ProjectBriefRevision(
            project_id=project.id,
            revision=1,
            content={"summary": "brief"},
        )
    )
    db.commit()
    snapshot = compute_readiness(db, project)
    assert snapshot.project_readiness == "design_active"

    batch = ImplementationBatch(
        project_id=project.id,
        root_scope_id=root.id,
        status="draft",
        design_snapshot={},
        impact_analysis={"summary": "计划草案"},
    )
    db.add(batch)
    db.commit()
    snapshot = compute_readiness(db, project)
    assert snapshot.project_readiness == "planning_ready"

    journey = build_project_journey(db, project)
    assert journey.stage == "planning"
    decisions = build_user_decisions(db, project, snapshot)
    assert any(d.decision_type == "batch_review" for d in decisions)
    graph = build_execution_graph(db, project)
    assert any(node.kind == "decision" for node in graph.nodes)
