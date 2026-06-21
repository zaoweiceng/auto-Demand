import asyncio
from pathlib import Path

import pytest
from sqlalchemy import select

from app.models import (
    DesignScope,
    DesignStatus,
    Project,
    RepositoryAnalysisRun,
    SharedCapability,
)
from app.schemas import ArchitecturePayload, NodePayload
from app.services.repository_analysis import (
    approve_imported_design,
    create_repository_analysis,
    execute_repository_analysis,
    parse_file,
    validate_architecture_evidence,
)


def write_workspace(root: Path) -> None:
    web = root / "apps" / "web" / "src"
    api = root / "apps" / "api" / "app"
    web.mkdir(parents=True)
    api.mkdir(parents=True)
    (root / "README.md").write_text("# 示例平台\n\n用于验证仓库架构解析。")
    (root / "package.json").write_text('{"name":"example","description":"示例多应用平台"}')
    (web / "App.tsx").write_text(
        'import { loadUser } from "./api";\n'
        "export interface User { id: string }\n"
        "export function App() { return loadUser(); }\n"
    )
    (web / "api.ts").write_text("export function loadUser() { return { id: '1' }; }\n")
    (api / "main.py").write_text(
        "from .service import load_user\n\ndef api_handler():\n    return load_user()\n"
    )
    (api / "service.py").write_text(
        "class UserService:\n    pass\n\ndef load_user():\n    return {'id': '1'}\n"
    )


def test_tree_sitter_and_python_parsers_capture_core_symbols(tmp_path: Path):
    write_workspace(tmp_path)

    typescript = parse_file(tmp_path, "apps/web/src/App.tsx")
    python = parse_file(tmp_path, "apps/api/app/main.py")

    assert typescript
    assert {symbol.name for symbol in typescript.symbols} >= {"User", "App"}
    assert python
    assert {symbol.name for symbol in python.symbols} == {"api_handler"}
    assert all(symbol.evidence_id for symbol in typescript.symbols + python.symbols)


@pytest.mark.parametrize(
    ("relative", "content", "expected"),
    [
        (
            "src/log_service.java",
            """
public class LogService {
    public void writeLog(String content) {}
}
""",
            {"LogService", "writeLog"},
        ),
        (
            "src/log_service.c",
            """
int write_log(const char *content) {
    return content == 0;
}
""",
            {"write_log"},
        ),
        (
            "src/log_service.cpp",
            """
class LogService {};
int query_logs(int page) {
    return page;
}
""",
            {"LogService", "query_logs"},
        ),
        (
            "src/LogService.cs",
            """
public class LogService {
    public void QueryLogs(int page) {}
}
""",
            {"LogService", "QueryLogs"},
        ),
    ],
)
def test_common_language_fallback_parsers(
    tmp_path: Path,
    relative: str,
    content: str,
    expected: set[str],
):
    path = tmp_path / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)

    fact = parse_file(tmp_path, relative)

    assert fact
    assert {symbol.name for symbol in fact.symbols} >= expected


def test_static_analysis_is_visible_while_waiting_for_model(db, tmp_path: Path):
    write_workspace(tmp_path)
    project = Project(
        name="Imported Workspace",
        slug="imported-workspace",
        goal="",
        description="",
        path=str(tmp_path),
        kind="existing",
        share_repository_context=True,
    )
    db.add(project)
    db.commit()
    run = create_repository_analysis(db, project)

    asyncio.run(execute_repository_analysis(run.id))
    db.expire_all()

    refreshed = db.get(RepositoryAnalysisRun, run.id)
    assert refreshed
    assert refreshed.status == "waiting_for_model"
    assert refreshed.root_scope_id
    assert refreshed.processed_files == 4
    assert refreshed.discovered_nodes >= 8
    assert refreshed.evidence_snapshot["evidence"]

    scopes = list(
        db.scalars(
            select(DesignScope)
            .where(DesignScope.project_id == project.id)
            .order_by(DesignScope.depth)
        ).all()
    )
    assert {scope.depth for scope in scopes} == {0, 1, 2}
    assert all(scope.status == DesignStatus.awaiting_approval for scope in scopes)
    evidence_ids = set(refreshed.evidence_snapshot["evidence"])
    assert all(
        set(node.details.get("evidence_refs", [])) <= evidence_ids
        for scope in scopes
        for node in scope.nodes
    )
    db.refresh(project)
    assert project.goal
    assert project.description


def test_model_architecture_cannot_invent_nodes_or_evidence():
    valid = ArchitecturePayload(
        name="项目",
        summary="",
        nodes=[
            NodePayload(
                key="service_layer",
                kind="system",
                label="服务层",
                details={
                    "architecture_role": "layer",
                    "evidence_refs": ["ev_known"],
                },
            )
        ],
        edges=[],
    )
    validate_architecture_evidence(
        valid,
        expected_keys={"service_layer"},
        known_evidence={"ev_known"},
    )

    valid.nodes[0].details["evidence_refs"] = ["ev_unknown"]
    with pytest.raises(ValueError, match="未知证据"):
        validate_architecture_evidence(
            valid,
            expected_keys={"service_layer"},
            known_evidence={"ev_known"},
        )


def test_failed_branch_retry_reuses_successful_static_snapshot(db, tmp_path: Path):
    write_workspace(tmp_path)
    project = Project(
        name="Retry Import",
        slug="retry-import",
        goal="Imported",
        path=str(tmp_path),
        kind="existing",
    )
    db.add(project)
    db.commit()
    run = create_repository_analysis(db, project)
    asyncio.run(execute_repository_analysis(run.id))
    db.expire_all()
    refreshed = db.get(RepositoryAnalysisRun, run.id)
    assert refreshed

    branch_id = "ev_retry_branch"
    refreshed.status = "queued"
    refreshed.failed_branches = [
        {
            "branch_id": branch_id,
            "path": "apps/api/app/main.py",
            "error": "temporary parser failure",
        }
    ]
    refreshed.evidence_snapshot = {
        **refreshed.evidence_snapshot,
        "retry_branch_ids": [branch_id],
    }
    db.commit()

    asyncio.run(execute_repository_analysis(run.id))
    db.expire_all()
    retried = db.get(RepositoryAnalysisRun, run.id)
    assert retried
    assert retried.status == "waiting_for_model"
    assert retried.failed_branches == []
    assert "retry_branch_ids" not in retried.evidence_snapshot


def test_successful_import_approval_marks_scopes_and_shared_resources(
    db,
    tmp_path: Path,
):
    write_workspace(tmp_path)
    project = Project(
        name="Approved Import",
        slug="approved-import",
        goal="Imported",
        path=str(tmp_path),
        kind="existing",
    )
    db.add(project)
    db.commit()
    run = create_repository_analysis(db, project)
    asyncio.run(execute_repository_analysis(run.id))
    db.expire_all()
    refreshed = db.get(RepositoryAnalysisRun, run.id)
    assert refreshed and refreshed.root_scope_id

    approve_imported_design(db, project)
    db.commit()

    scopes = list(db.scalars(select(DesignScope).where(DesignScope.project_id == project.id)).all())
    assert scopes
    assert all(scope.status == DesignStatus.approved for scope in scopes)
    resources = list(
        db.scalars(select(SharedCapability).where(SharedCapability.project_id == project.id)).all()
    )
    assert resources
    assert all(item.implementation_status == "implemented" for item in resources)
