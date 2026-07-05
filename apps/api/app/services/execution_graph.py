"""Execution Graph 聚合。

把执行状态提升为图视图：节点来源于实现任务、项目功能任务、系统活动与决策，
边表达依赖、升级、被决策阻塞与后台派生关系。状态映射区分「自动修复中」与
「等待审批」「被依赖阻塞」「终态失败」。
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    ActionRequest,
    DesignScope,
    ImplementationDependency,
    ImplementationRun,
    JobStatus,
    Project,
    ProjectActionRun,
)
from app.schemas import ExecutionGraph, ExecutionGraphEdge, ExecutionGraphNode
from app.services.readiness import (
    AUTO_RECOVERING_STAGES,
    WAITING_APPROVAL_STAGES,
    WAITING_SOLUTION_STAGES,
    _terminal_implementation_failed,
)
from app.services.user_decisions import build_user_decisions


def build_execution_graph(db: Session, project: Project) -> ExecutionGraph:
    nodes: list[ExecutionGraphNode] = []
    edges: list[ExecutionGraphEdge] = []
    node_ids: set[str] = set()

    scope_names = {
        scope.id: scope.name
        for scope in db.scalars(
            select(DesignScope).where(DesignScope.project_id == project.id)
        ).all()
    }

    runs = list(
        db.scalars(
            select(ImplementationRun)
            .where(
                ImplementationRun.project_id == project.id,
                ImplementationRun.job_id.is_not(None),
            )
            .order_by(ImplementationRun.created_at)
        ).all()
    )
    run_node_id: dict[str, str] = {}
    for run in runs:
        node_id = f"impl:{run.id}"
        run_node_id[run.id] = node_id
        node_ids.add(node_id)
        status = _implementation_status(run)
        nodes.append(
            ExecutionGraphNode(
                id=node_id,
                kind="implementation",
                title=scope_names.get(run.scope_id, run.summary or "实现任务"),
                summary=run.summary or "",
                status=status,
                stage=run.stage,
                severity=_severity_for_status(status),
                scope_id=run.scope_id,
                run_id=run.id,
                block_reason=_run_block_reason(run, status),
                progress=_run_progress(run),
                detail_ref={"run_id": run.id, "scope_id": run.scope_id},
            )
        )

    # 依赖边（depends_on）
    dependencies = list(
        db.scalars(
            select(ImplementationDependency)
            .join(
                ImplementationRun,
                ImplementationDependency.implementation_id == ImplementationRun.id,
            )
            .where(ImplementationRun.project_id == project.id)
        ).all()
    )
    for dependency in dependencies:
        source = run_node_id.get(dependency.implementation_id)
        target = run_node_id.get(dependency.depends_on_id)
        if source and target:
            edges.append(
                ExecutionGraphEdge(source=source, target=target, kind="depends_on")
            )

    # 项目功能任务节点 + 升级边
    actions = list(
        db.scalars(
            select(ProjectActionRun)
            .where(ProjectActionRun.project_id == project.id)
            .order_by(ProjectActionRun.created_at)
        ).all()
    )
    for action in actions:
        node_id = f"action:{action.id}"
        node_ids.add(node_id)
        status = _project_action_status(action)
        nodes.append(
            ExecutionGraphNode(
                id=node_id,
                kind="project_action",
                title=f"项目任务：{action.action_type}",
                summary=action.instruction or "",
                status=status,
                stage=action.stage,
                severity=_severity_for_status(status),
                action_id=action.id,
                progress=_action_progress(action),
                detail_ref={"project_action_id": action.id},
            )
        )

    # 升级边：实现任务 selected_solution 指向对应 project action
    for run in runs:
        selected = run.selected_solution if isinstance(run.selected_solution, dict) else {}
        upgraded_action_id = selected.get("project_action_id")
        if upgraded_action_id:
            source = run_node_id.get(run.id)
            target = f"action:{upgraded_action_id}"
            if source and target in node_ids:
                edges.append(
                    ExecutionGraphEdge(source=source, target=target, kind="upgraded_to")
                )

    # 系统活动节点：仅纳入进行中/失败的关键 action request
    activity_requests = list(
        db.scalars(
            select(ActionRequest)
            .where(
                ActionRequest.project_id == project.id,
                ActionRequest.status.in_(["queued", "running", "interrupted", "failed"]),
            )
            .order_by(ActionRequest.created_at)
        ).all()
    )
    for request in activity_requests:
        node_id = f"activity:{request.id}"
        node_ids.add(node_id)
        status = _activity_status(request)
        nodes.append(
            ExecutionGraphNode(
                id=node_id,
                kind="system_activity",
                title=f"系统活动：{request.action_type}",
                summary=request.message or "",
                status=status,
                stage=request.stage,
                severity=_severity_for_status(status),
                progress=request.progress or None,
                detail_ref={"action_request_id": request.id},
            )
        )
        # 后台派生边：action request 指向其目标运行
        target_node = None
        if request.target_type == "implementation":
            target_node = run_node_id.get(request.target_id)
        elif request.target_type == "project_action":
            candidate = f"action:{request.target_id}"
            target_node = candidate if candidate in node_ids else None
        if target_node:
            edges.append(
                ExecutionGraphEdge(
                    source=node_id, target=target_node, kind="spawned_by_system"
                )
            )

    # 决策节点：待审批/待审阅，并从决策指向被阻塞节点
    decision_nodes, decision_edges = _decision_nodes(db, project, run_node_id, node_ids)
    nodes.extend(decision_nodes)
    edges.extend(decision_edges)

    summary = {
        "running": sum(1 for node in nodes if node.status == "running"),
        "blocked": sum(1 for node in nodes if node.status == "blocked"),
        "needs_review": sum(1 for node in nodes if node.status == "needs_review"),
        "needs_approval": sum(1 for node in nodes if node.status == "needs_approval"),
        "auto_recovering": sum(1 for node in nodes if node.status == "auto_recovering"),
        "failed_terminal": sum(1 for node in nodes if node.status == "failed_terminal"),
    }
    focus_node_id = _focus_node(nodes)
    return ExecutionGraph(
        nodes=nodes,
        edges=edges,
        focus_node_id=focus_node_id,
        summary=summary,
    )


def _implementation_status(run: ImplementationRun) -> str:
    if run.status == JobStatus.completed:
        return "completed"
    if run.stage in AUTO_RECOVERING_STAGES:
        return "auto_recovering"
    if run.stage in WAITING_APPROVAL_STAGES:
        return "needs_approval"
    if run.stage in WAITING_SOLUTION_STAGES:
        # 有候选方案且未选择 → 需要用户审阅决策；否则视为自动恢复中
        if (run.solution_options or []) and not run.selected_solution:
            return "needs_review"
        return "auto_recovering"
    if run.status == JobStatus.running:
        return "running"
    if run.status == JobStatus.queued:
        return "queued"
    if run.status in {JobStatus.failed, JobStatus.interrupted, JobStatus.cancelled}:
        if _terminal_implementation_failed(run):
            return "failed_terminal"
        # 中断但可恢复 / 尚未耗尽重试 → 自动恢复中
        return "auto_recovering"
    return "queued"


def _project_action_status(action: ProjectActionRun) -> str:
    if action.status == JobStatus.completed:
        return "completed"
    if action.stage == "draft":
        return "needs_review"
    if action.stage in AUTO_RECOVERING_STAGES:
        return "auto_recovering"
    if action.stage in WAITING_APPROVAL_STAGES:
        return "needs_approval"
    if action.stage in WAITING_SOLUTION_STAGES:
        if (action.solution_options or []) and not action.selected_solution:
            return "needs_review"
        return "auto_recovering"
    if action.status == JobStatus.running:
        return "running"
    if action.status == JobStatus.queued:
        return "queued"
    if action.status in {JobStatus.failed, JobStatus.interrupted, JobStatus.cancelled}:
        if action.repair_attempts < action.max_repairs:
            return "auto_recovering"
        return "failed_terminal"
    return "queued"


def _activity_status(request: ActionRequest) -> str:
    if request.status == "running":
        return "running"
    if request.status == "queued":
        return "queued"
    if request.status == "interrupted":
        return "auto_recovering"
    if request.status == "failed":
        return "failed_terminal" if not request.retryable else "auto_recovering"
    return "queued"


def _severity_for_status(status: str) -> str:
    if status in {"failed_terminal", "blocked", "needs_approval"}:
        return "critical"
    if status in {"needs_review", "auto_recovering"}:
        return "warning"
    return "info"


def _run_block_reason(run: ImplementationRun, status: str) -> str | None:
    if status in {"needs_review", "auto_recovering"} and run.last_failure:
        failure = run.last_failure if isinstance(run.last_failure, dict) else {}
        return str(failure.get("message") or "") or None
    return None


def _run_progress(run: ImplementationRun) -> int | None:
    if run.status == JobStatus.completed:
        return 100
    return None


def _action_progress(action: ProjectActionRun) -> int | None:
    if action.status == JobStatus.completed:
        return 100
    return None


def _decision_nodes(
    db: Session,
    project: Project,
    run_node_id: dict[str, str],
    node_ids: set[str],
) -> tuple[list[ExecutionGraphNode], list[ExecutionGraphEdge]]:
    decisions = build_user_decisions(db, project)
    nodes: list[ExecutionGraphNode] = []
    edges: list[ExecutionGraphEdge] = []
    for decision in decisions:
        node_id = f"decision:{decision.id}"
        status = "needs_approval" if _is_approval(decision.decision_type) else "needs_review"
        nodes.append(
            ExecutionGraphNode(
                id=node_id,
                kind="decision",
                title=decision.title,
                summary=decision.summary,
                status=status,
                stage=decision.decision_type,
                severity=decision.severity,
                decision_id=decision.id,
                scope_id=decision.detail_ref.get("scope_id"),
                run_id=decision.detail_ref.get("run_id"),
                action_id=decision.detail_ref.get("project_action_id"),
                detail_ref=decision.detail_ref,
            )
        )
        # 从决策指向被阻塞节点（blocked_by_decision）
        target = None
        run_id = decision.detail_ref.get("run_id")
        action_id = decision.detail_ref.get("project_action_id")
        if run_id and run_id in run_node_id:
            target = run_node_id[run_id]
        elif action_id and f"action:{action_id}" in node_ids:
            target = f"action:{action_id}"
        if target:
            edges.append(
                ExecutionGraphEdge(
                    source=node_id, target=target, kind="blocked_by_decision"
                )
            )
    return nodes, edges


def _is_approval(decision_type: str) -> bool:
    return decision_type in {"command_approval", "project_action_approval"}


def _focus_node(nodes: list[ExecutionGraphNode]) -> str | None:
    priority = [
        "needs_approval",
        "needs_review",
        "blocked",
        "failed_terminal",
        "running",
        "auto_recovering",
    ]
    for status in priority:
        for node in nodes:
            if node.status == status:
                return node.id
    return None
