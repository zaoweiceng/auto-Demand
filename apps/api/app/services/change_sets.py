import copy
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    DesignScope,
    DesignStatus,
    Project,
    ProjectChangeSet,
)
from app.schemas import EdgePayload, NodePayload
from app.services.design import (
    graph_snapshot,
    redesign_scope,
    replace_graph,
    save_revision,
)


def project_design_snapshot(db: Session, project_id: str) -> dict[str, Any]:
    scopes = list(
        db.scalars(
            select(DesignScope)
            .where(DesignScope.project_id == project_id)
            .order_by(DesignScope.depth, DesignScope.created_at)
        ).all()
    )
    return {
        "scopes": [
            {
                "id": scope.id,
                "project_id": scope.project_id,
                "parent_scope_id": scope.parent_scope_id,
                "source_node_id": scope.source_node_id,
                "name": scope.name,
                "depth": scope.depth,
                "status": scope.status.value,
                "revision": scope.revision,
                "viewport": scope.viewport,
                "implementation_status": scope.implementation_status,
                "implemented_revision": scope.implemented_revision,
                "graph": graph_snapshot(scope),
            }
            for scope in scopes
        ]
    }


def ensure_baseline_change_set(db: Session, project: Project) -> ProjectChangeSet:
    if project.current_change_set_id:
        current = db.get(ProjectChangeSet, project.current_change_set_id)
        if current:
            return current
    current = ProjectChangeSet(
        project_id=project.id,
        parent_id=None,
        source="baseline",
        instruction="",
        summary="升级后的设计基线",
        status="applied",
        impact_analysis={"affected": []},
        design_snapshot=project_design_snapshot(db, project.id),
    )
    db.add(current)
    db.flush()
    project.current_change_set_id = current.id
    db.flush()
    return current


def descendant_ids(db: Session, scope_id: str) -> list[str]:
    result: list[str] = []
    pending = [scope_id]
    while pending:
        parent_id = pending.pop(0)
        children = list(
            db.scalars(select(DesignScope).where(DesignScope.parent_scope_id == parent_id)).all()
        )
        result.extend(child.id for child in children)
        pending.extend(child.id for child in children)
    return result


def create_change_set_preview(
    db: Session,
    project: Project,
    scope: DesignScope,
    *,
    nodes: list[NodePayload],
    edges: list[EdgePayload],
    viewport: dict[str, Any] | None,
    instruction: str,
    source: str,
) -> ProjectChangeSet:
    parent = ensure_baseline_change_set(db, project)
    snapshot = copy.deepcopy(project_design_snapshot(db, project.id))
    target = next(item for item in snapshot["scopes"] if item["id"] == scope.id)
    old_keys = {node["key"] for node in target["graph"]["nodes"]}
    new_keys = {node.key for node in nodes}
    removed = sorted(old_keys - new_keys)
    if source == "natural_language" and removed:
        deletion_words = ("删除", "移除", "去掉", "remove", "delete")
        if not any(word in instruction.casefold() for word in deletion_words):
            raise ValueError("最小修改校验失败：自然语言指令未明确要求删除现有节点")
    target["revision"] = int(target["revision"]) + 1
    target["status"] = DesignStatus.awaiting_approval.value
    target["viewport"] = viewport
    target["implementation_status"] = (
        "changes_pending" if target["implemented_revision"] is not None else "not_started"
    )
    target["graph"] = {
        "name": target["graph"].get("name", scope.name),
        "nodes": [node.model_dump() for node in nodes],
        "edges": [edge.model_dump() for edge in edges],
    }
    descendants = descendant_ids(db, scope.id)
    implementing = db.scalar(
        select(DesignScope).where(
            DesignScope.id.in_(descendants),
            DesignScope.status == DesignStatus.implementing,
        )
    )
    if implementing:
        raise ValueError("存在正在实现的子级，完成或中断后才能修改父级设计")
    for item in snapshot["scopes"]:
        if item["id"] in descendants:
            item["_previous_status"] = item["status"]
            item["_previous_implementation_status"] = item["implementation_status"]
            item["status"] = DesignStatus.stale.value
            if item["implemented_revision"] is not None:
                item["implementation_status"] = "changes_pending"
    change_set = ProjectChangeSet(
        project_id=project.id,
        parent_id=parent.id,
        source=source,
        instruction=instruction,
        summary=f"修改 {scope.name}",
        status="draft",
        impact_analysis={
            "root_scope_id": scope.id,
            "added_node_keys": sorted(new_keys - old_keys),
            "removed_node_keys": removed,
            "affected": [{"scope_id": scope.id, "reason": "直接修改"}]
            + [
                {"scope_id": item, "reason": "上层设计发生变化，需要重新复核"}
                for item in descendants
            ],
        },
        design_snapshot=snapshot,
    )
    db.add(change_set)
    db.commit()
    db.refresh(change_set)
    return change_set


def _semantic_graph(graph: dict[str, Any]) -> dict[str, Any]:
    return {
        "nodes": [
            {key: value for key, value in node.items() if key != "position"}
            for node in graph.get("nodes", [])
        ],
        "edges": graph.get("edges", []),
    }


async def expand_recursive_changes(
    db: Session,
    project: Project,
    change_set: ProjectChangeSet,
) -> None:
    root_scope_id = change_set.impact_analysis.get("root_scope_id")
    if not root_scope_id:
        return
    affected = [
        item["scope_id"]
        for item in change_set.impact_analysis.get("affected", [])
        if item["scope_id"] != root_scope_id
    ]
    snapshot_by_id = {item["id"]: item for item in change_set.design_snapshot.get("scopes", [])}
    scopes = {
        scope.id: scope
        for scope in db.scalars(
            select(DesignScope).where(DesignScope.id.in_(affected)).order_by(DesignScope.depth)
        ).all()
    }
    changed_ids: list[str] = []
    root_snapshot = snapshot_by_id.get(root_scope_id, {})
    for scope_id in affected:
        scope = scopes.get(scope_id)
        target = snapshot_by_id.get(scope_id)
        if not scope or not target:
            continue
        parent_snapshot = snapshot_by_id.get(scope.parent_scope_id or "", root_snapshot)
        architecture = await redesign_scope(
            db,
            project,
            scope,
            (
                "上层组件已经发生以下变更，请判断当前子组件是否必须随之调整。"
                "优先原样保留；只有契约、职责或依赖确实受影响时才做最小修改。"
                f"\n用户原始指令：{change_set.instruction or change_set.summary}"
                f"\n上层变更：{change_set.impact_analysis}"
                f"\n修改后的直接上层设计：{parent_snapshot.get('graph', {})}"
            ),
            False,
        )
        old_graph = target["graph"]
        old_positions = {
            node["key"]: node.get("position", {}) for node in old_graph.get("nodes", [])
        }
        next_nodes = []
        for node in architecture.nodes:
            payload = node.model_dump()
            if node.key in old_positions:
                payload["position"] = old_positions[node.key]
            next_nodes.append(payload)
        next_graph = {
            "name": architecture.name,
            "nodes": next_nodes,
            "edges": [edge.model_dump() for edge in architecture.edges],
        }
        if _semantic_graph(next_graph) == _semantic_graph(old_graph):
            target["status"] = target.pop("_previous_status", target["status"])
            target["implementation_status"] = target.pop(
                "_previous_implementation_status",
                target["implementation_status"],
            )
            continue
        target.pop("_previous_status", None)
        target.pop("_previous_implementation_status", None)
        target["graph"] = next_graph
        target["revision"] = int(target["revision"]) + 1
        target["status"] = DesignStatus.awaiting_approval.value
        target["implementation_status"] = (
            "changes_pending" if target["implemented_revision"] is not None else "not_started"
        )
        changed_ids.append(scope_id)
    for item in change_set.impact_analysis.get("affected", []):
        if item["scope_id"] in changed_ids:
            item["reason"] = "上层变更要求递归进行最小调整"
        elif item["scope_id"] != root_scope_id:
            item["reason"] = "已检查，无需修改；保留原设计"
    change_set.design_snapshot = dict(change_set.design_snapshot)
    change_set.impact_analysis = dict(change_set.impact_analysis)


def apply_design_snapshot(
    db: Session,
    project: Project,
    change_set: ProjectChangeSet,
) -> None:
    rows = {
        scope.id: scope
        for scope in db.scalars(
            select(DesignScope).where(DesignScope.project_id == project.id)
        ).all()
    }
    snapshot_ids: set[str] = set()
    for item in change_set.design_snapshot.get("scopes", []):
        scope = rows.get(item["id"])
        if not scope:
            continue
        snapshot_ids.add(scope.id)
        save_revision(db, scope, f"切换前：{change_set.summary}")
        scope.name = item["name"]
        scope.parent_scope_id = item["parent_scope_id"]
        scope.source_node_id = item["source_node_id"]
        scope.depth = item["depth"]
        scope.status = DesignStatus(item["status"])
        scope.revision = item["revision"]
        scope.viewport = item["viewport"]
        scope.implementation_status = item["implementation_status"]
        scope.implemented_revision = item["implemented_revision"]
        graph = item["graph"]
        replace_graph(
            db,
            scope,
            [NodePayload.model_validate(node) for node in graph.get("nodes", [])],
            [EdgePayload.model_validate(edge) for edge in graph.get("edges", [])],
        )
    for scope_id, scope in rows.items():
        if scope_id not in snapshot_ids:
            scope.status = DesignStatus.stale
            scope.implementation_status = (
                "changes_pending" if scope.implemented_revision is not None else "not_started"
            )
    project.current_change_set_id = change_set.id
    change_set.status = "applied"
    db.commit()


def checkout_change_set(
    db: Session,
    project: Project,
    change_set: ProjectChangeSet,
) -> ProjectChangeSet:
    if change_set.project_id != project.id:
        raise ValueError("变更集不属于当前项目")
    apply_design_snapshot(db, project, change_set)
    db.refresh(change_set)
    return change_set
