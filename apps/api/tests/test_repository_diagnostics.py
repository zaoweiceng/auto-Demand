from pathlib import Path

from app.models import Project
from app.services.repository_diagnostics import (
    build_repository_diagnostic_bundle,
    repair_progress,
    validate_plan_against_evidence,
)


def test_diagnostics_find_duplicate_interface_and_real_consumers(db, tmp_path: Path):
    project = Project(
        name="日志服务",
        slug="log-service-diagnostics",
        goal="修复接口",
        path=str(tmp_path),
    )
    db.add(project)
    db.commit()
    (tmp_path / "service.go").write_text(
        """
package service
type LogService interface { QueryLogs(QueryFilter) ([]Log, error) }
func Use(s LogService, filter QueryFilter) { s.QueryLogs(filter) }
"""
    )
    (tmp_path / "interfaces.go").write_text(
        """
package service
type LogService interface {}
"""
    )
    failure = {
        "output": "interfaces.go:3:6: LogService redeclared in this block",
        "message": "重复接口",
    }

    bundle = build_repository_diagnostic_bundle(db, project.id, tmp_path, failure)

    assert len(bundle["duplicates"]["LogService"]) == 2
    assert bundle["references"]["LogService"]
    problems = validate_plan_against_evidence(
        {
            "files": [
                {
                    "path": "interfaces.go",
                    "action": "update",
                    "content": "package service\ntype LogService interface {}\n",
                }
            ],
            "diagnosis": {},
            "capability_changes": [],
        },
        bundle,
    )
    assert any("空接口" in item for item in problems)


def test_missing_request_prefers_existing_similar_type(db, tmp_path: Path):
    project = Project(
        name="查询服务",
        slug="query-service-diagnostics",
        goal="复用查询契约",
        path=str(tmp_path),
    )
    db.add(project)
    db.commit()
    (tmp_path / "query.go").write_text(
        """
package query
type QueryFilter struct { Keywords string }
func Build(request QueryRequest) QueryFilter { return QueryFilter{} }
"""
    )
    failure = {
        "output": "query.go:4:20: undefined: QueryRequest",
        "message": "缺少请求类型",
    }

    bundle = build_repository_diagnostic_bundle(db, project.id, tmp_path, failure)

    assert "QueryFilter" in bundle["similar_symbols"]["QueryRequest"]
    problems = validate_plan_against_evidence(
        {
            "files": [
                {
                    "path": "request.go",
                    "action": "create",
                    "content": "package query\ntype QueryRequest struct { Keywords string }\n",
                }
            ],
            "diagnosis": {},
            "capability_changes": [],
        },
        bundle,
    )
    assert any("缺少调用点完整结构证据" in item for item in problems)


def test_changed_missing_symbol_is_not_automatically_progress():
    previous = {
        "command_index": 2,
        "diagnostics": [
            {
                "kind": "missing_symbol",
                "path": "service.go",
                "symbol": "QueryFilter",
            }
        ],
    }
    current = {
        "command_index": 2,
        "output": "service.go:20:4: undefined: TimePoint",
    }

    result = repair_progress(previous, current)

    assert result["progressed"] is False
    assert result["reason"] == "diagnostics_moved_without_reduction"


def test_advancing_validation_command_is_progress():
    previous = {
        "command_index": 2,
        "diagnostics": [
            {
                "kind": "missing_symbol",
                "path": "service.go",
                "symbol": "QueryFilter",
            }
        ],
    }
    current = {
        "command_index": 3,
        "output": "handler.go:10:4: undefined: Handler",
    }

    assert repair_progress(previous, current)["progressed"] is True


def test_unused_import_diagnostic_includes_source_context(db, tmp_path: Path):
    project = Project(
        name="导入诊断",
        slug="unused-import-diagnostics",
        goal="清理导入",
        path=str(tmp_path),
    )
    db.add(project)
    db.commit()
    source = tmp_path / "scheduled_tasks.go"
    source.write_text(
        """
package service
import (
    "context"
    "example/internal/model"
)
func Run(ctx context.Context) {}
"""
    )

    bundle = build_repository_diagnostic_bundle(
        db,
        project.id,
        tmp_path,
        {"output": ('scheduled_tasks.go:5:5: "example/internal/model" imported and not used')},
    )

    snippets = bundle["files"][0]["diagnostic_snippets"]
    assert "example/internal/model" in snippets[0]["snippet"]


def test_qualified_missing_symbol_uses_actual_symbol_name():
    result = repair_progress(
        {
            "diagnostics": [
                {
                    "kind": "missing_symbol",
                    "path": "handler.go",
                    "symbol": "OldService",
                }
            ]
        },
        {"output": ("handler.go:14:23: undefined: service.QueryService")},
    )

    assert result["introduced"][0][2] == "QueryService"
