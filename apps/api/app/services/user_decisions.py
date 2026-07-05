"""User Decisions 待办中心聚合。

把散落在设计审阅、批次审阅、命令审批、项目功能审批、方案选择、高影响阻塞等处的
「需要用户处理」事项收口到一个统一入口。处于自动修复中的任务不会进入待办。
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    DesignScope,
    DesignStatus,
    ImplementationBatch,
    ImplementationCommandApproval,
    ImplementationRun,
    JobStatus,
    Project,
    ProjectActionCommandApproval,
    ProjectActionRun,
)
from app.schemas import UserDecision
from app.services.readiness import (
    AUTO_RECOVERING_STAGES,
    ReadinessSnapshot,
    compute_readiness,
)


def build_user_decisions(
    db: Session,
    project: Project,
    readiness: ReadinessSnapshot | None = None,
) -> list[UserDecision]:
    readiness = readiness or compute_readiness(db, project)
    decisions: list[UserDecision] = []
    decisions.extend(_design_reviews(db, project))
    decisions.extend(_batch_reviews(db, project))
    decisions.extend(_command_approvals(db, project))
    decisions.extend(_project_action_decisions(db, project))
    decisions.extend(_solution_selections(db, project))
    return decisions


def _design_reviews(db: Session, project: Project) -> list[UserDecision]:
    scopes = list(
        db.scalars(
            select(DesignScope).where(
                DesignScope.project_id == project.id,
                DesignScope.status == DesignStatus.awaiting_approval,
            )
        ).all()
    )
    decisions: list[UserDecision] = []
    for scope in scopes:
        is_root = scope.parent_scope_id is None
        decisions.append(
            UserDecision(
                id=f"design_review:{scope.id}",
                decision_type="design_review",
                title=f"确认设计：{scope.name}",
                summary="该设计层级已生成结构，等待你审阅并确认。",
                severity="warning" if is_root else "info",
                source_kind="design_scope",
                source_id=scope.id,
                recommended_action="审阅设计结构并确认",
                available_actions=[
                    {"action": "approve", "label": "确认设计"},
                    {"action": "redesign", "label": "重新设计"},
                ],
                requires_user_input=True,
                detail_ref={"scope_id": scope.id},
            )
        )
    return decisions


def _batch_reviews(db: Session, project: Project) -> list[UserDecision]:
    batches = list(
        db.scalars(
            select(ImplementationBatch).where(
                ImplementationBatch.project_id == project.id,
                ImplementationBatch.status == "draft",
            )
        ).all()
    )
    decisions: list[UserDecision] = []
    for batch in batches:
        impact = batch.impact_analysis if isinstance(batch.impact_analysis, dict) else {}
        summary = str(impact.get("summary") or "递归实现计划草案已生成，等待你审阅并提交执行。")
        decisions.append(
            UserDecision(
                id=f"batch_review:{batch.id}",
                decision_type="batch_review",
                title="审阅递归实现计划",
                summary=summary,
                severity="warning",
                source_kind="implementation_batch",
                source_id=batch.id,
                recommended_action="审阅实现计划并提交执行",
                available_actions=[
                    {"action": "approve", "label": "提交执行"},
                    {"action": "retry_preview", "label": "重新生成计划"},
                ],
                requires_user_input=True,
                detail_ref={"batch_id": batch.id, "root_scope_id": batch.root_scope_id},
            )
        )
    return decisions


def _command_approvals(db: Session, project: Project) -> list[UserDecision]:
    approvals = list(
        db.scalars(
            select(ImplementationCommandApproval)
            .join(
                ImplementationRun,
                ImplementationCommandApproval.implementation_id == ImplementationRun.id,
            )
            .where(
                ImplementationRun.project_id == project.id,
                ImplementationCommandApproval.status == "pending",
            )
        ).all()
    )
    decisions: list[UserDecision] = []
    for approval in approvals:
        decisions.append(
            UserDecision(
                id=f"command_approval:{approval.id}",
                decision_type="command_approval",
                title="高风险命令等待审批",
                summary=approval.reason or approval.command,
                severity="critical",
                source_kind="implementation_command_approval",
                source_id=approval.id,
                recommended_action="逐条批准或拒绝高风险命令",
                available_actions=[
                    {"action": "approve", "label": "批准命令"},
                    {"action": "reject", "label": "拒绝命令"},
                    {"action": "revise", "label": "提出修改意见"},
                ],
                requires_user_input=True,
                detail_ref={
                    "approval_id": approval.id,
                    "run_id": approval.implementation_id,
                },
            )
        )
    return decisions


def _project_action_decisions(db: Session, project: Project) -> list[UserDecision]:
    decisions: list[UserDecision] = []
    # 项目功能命令审批
    approvals = list(
        db.scalars(
            select(ProjectActionCommandApproval)
            .join(
                ProjectActionRun,
                ProjectActionCommandApproval.project_action_id == ProjectActionRun.id,
            )
            .where(
                ProjectActionRun.project_id == project.id,
                ProjectActionCommandApproval.status == "pending",
            )
        ).all()
    )
    for approval in approvals:
        decisions.append(
            UserDecision(
                id=f"project_action_approval:{approval.id}",
                decision_type="project_action_approval",
                title="项目任务命令等待审批",
                summary=approval.reason or approval.command,
                severity="critical",
                source_kind="project_action_command_approval",
                source_id=approval.id,
                recommended_action="批准或拒绝项目任务命令",
                available_actions=[
                    {"action": "approve", "label": "批准命令"},
                    {"action": "reject", "label": "拒绝命令"},
                    {"action": "revise", "label": "提出修改意见"},
                ],
                requires_user_input=True,
                detail_ref={
                    "approval_id": approval.id,
                    "project_action_id": approval.project_action_id,
                },
            )
        )
    # 项目功能计划草案待审批（stage=draft，尚未排队执行）
    draft_actions = list(
        db.scalars(
            select(ProjectActionRun).where(
                ProjectActionRun.project_id == project.id,
                ProjectActionRun.stage == "draft",
                ProjectActionRun.status == JobStatus.queued,
            )
        ).all()
    )
    for action in draft_actions:
        decisions.append(
            UserDecision(
                id=f"project_action_approval:draft:{action.id}",
                decision_type="project_action_approval",
                title=f"确认项目任务：{action.action_type}",
                summary="项目功能任务计划已生成，等待你确认并执行。",
                severity="warning",
                source_kind="project_action",
                source_id=action.id,
                recommended_action="审阅项目任务计划并确认执行",
                available_actions=[
                    {"action": "approve", "label": "确认执行"},
                    {"action": "regenerate", "label": "重新生成"},
                ],
                requires_user_input=True,
                detail_ref={"project_action_id": action.id},
            )
        )
    return decisions


def _has_unselected_options(run: ImplementationRun | ProjectActionRun) -> bool:
    options = run.solution_options or []
    return bool(options) and not run.selected_solution


def _solution_selections(db: Session, project: Project) -> list[UserDecision]:
    decisions: list[UserDecision] = []
    # 实现任务方案选择：仅当 stage=waiting_solution 且存在候选方案而未选择时才需要用户处理。
    # 自动修复中（repairing / solution_planning）不进入待办。
    runs = list(
        db.scalars(
            select(ImplementationRun).where(
                ImplementationRun.project_id == project.id,
                ImplementationRun.stage == "waiting_solution",
            )
        ).all()
    )
    for run in runs:
        if run.stage in AUTO_RECOVERING_STAGES:
            continue
        if not _has_unselected_options(run):
            continue
        failure = run.last_failure if isinstance(run.last_failure, dict) else {}
        summary = str(failure.get("message") or "执行遇到需要人工决策的分歧，请选择修复方案。")
        decisions.append(
            UserDecision(
                id=f"solution_selection:impl:{run.id}",
                decision_type="solution_selection",
                title="选择修复方案",
                summary=summary,
                severity="warning",
                source_kind="implementation_run",
                source_id=run.id,
                recommended_action="从候选方案中选择或提交自定义方案",
                available_actions=[
                    {"action": "select_solution", "label": "选择方案"},
                ],
                requires_user_input=True,
                detail_ref={"run_id": run.id},
            )
        )
    # 项目功能任务方案选择
    actions = list(
        db.scalars(
            select(ProjectActionRun).where(
                ProjectActionRun.project_id == project.id,
                ProjectActionRun.stage == "waiting_solution",
            )
        ).all()
    )
    for action in actions:
        if action.stage in AUTO_RECOVERING_STAGES:
            continue
        if not _has_unselected_options(action):
            continue
        failure = action.last_failure if isinstance(action.last_failure, dict) else {}
        summary = str(failure.get("message") or "项目任务遇到需要人工决策的分歧，请选择方案。")
        decisions.append(
            UserDecision(
                id=f"solution_selection:action:{action.id}",
                decision_type="solution_selection",
                title="选择项目任务方案",
                summary=summary,
                severity="warning",
                source_kind="project_action",
                source_id=action.id,
                recommended_action="从候选方案中选择或提交自定义方案",
                available_actions=[
                    {"action": "select_solution", "label": "选择方案"},
                ],
                requires_user_input=True,
                detail_ref={"project_action_id": action.id},
            )
        )
    return decisions
