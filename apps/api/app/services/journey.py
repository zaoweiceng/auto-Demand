"""Journey 聚合与项目自动推进 orchestrator。

`build_project_journey` 汇总项目主流程视图，供设计驾驶舱消费。
`start_project_journey` 是项目创建后的自动推进 orchestrator，串联已有能力，
以非阻塞后台任务方式执行；单步失败不会抛出到顶层，而是让 journey 的 blocking_reasons 反映。
"""

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.models import (
    DesignScope,
    Project,
    ProjectBriefRevision,
)
from app.schemas import (
    JourneyBlockingReason,
    JourneyRecommendedAction,
    ProjectJourney,
    ReadinessSummary,
)
from app.services.design import create_intake, generate_scope
from app.services.readiness import ReadinessSnapshot, compute_readiness
from app.services.user_decisions import build_user_decisions

logger = logging.getLogger(__name__)

_STAGE_BY_READINESS = {
    "bootstrapping": "project",
    "context_ready": "project",
    "design_active": "design",
    "planning_ready": "planning",
    "execution_active": "execution",
}


def build_project_journey(db: Session, project: Project) -> ProjectJourney:
    readiness = compute_readiness(db, project)
    decisions = build_user_decisions(db, project, readiness)
    blocking_reasons = _blocking_reasons(readiness)
    stage = _STAGE_BY_READINESS.get(readiness.project_readiness, "project")
    status = _status(readiness, decisions, blocking_reasons)
    recommended_actions = _recommended_actions(readiness, decisions)
    mode_hints = _mode_hints(readiness, stage, decisions)
    return ProjectJourney(
        project_id=project.id,
        stage=stage,
        status=status,
        readiness=ReadinessSummary(**readiness.as_dict()),
        blocking_reasons=blocking_reasons,
        recommended_actions=recommended_actions,
        pending_decisions=decisions,
        mode_hints=mode_hints,
    )


def _blocking_reasons(readiness: ReadinessSnapshot) -> list[JourneyBlockingReason]:
    reasons: list[JourneyBlockingReason] = []
    if readiness.repository_analysis_active:
        reasons.append(
            JourneyBlockingReason(
                code="repository_analysis_running",
                title="正在解析已有仓库",
                detail="系统正在扫描并理解现有代码，完成后会自动继续推进。",
                auto_actions=["repository_analysis"],
                requires_user_input=False,
            )
        )
    if readiness.repository_analysis_failed:
        reasons.append(
            JourneyBlockingReason(
                code="repository_analysis_failed",
                title="仓库解析失败",
                detail="仓库解析未成功，可重试解析后继续。",
                requires_user_input=True,
            )
        )
    if readiness.expansion_active:
        reasons.append(
            JourneyBlockingReason(
                code="design_expansion_running",
                title="正在递归细化设计",
                detail="系统正在自动生成子层级设计，完成后会继续推进。",
                auto_actions=["design_expansion"],
                requires_user_input=False,
            )
        )
    if readiness.expansion_failed:
        reasons.append(
            JourneyBlockingReason(
                code="design_expansion_failed",
                title="部分设计分支细化失败",
                detail="存在细化失败的分支，可提高上限后重试。",
                requires_user_input=True,
                # 一旦进入实现/执行阶段，遗留的细化失败不再阻塞主流程，允许直接忽略该提示。
                dismissible=(
                    readiness.has_draft_batch
                    or readiness.has_active_batch
                    or readiness.implementation_running
                ),
            )
        )
    if readiness.implementation_failed_terminal:
        reasons.append(
            JourneyBlockingReason(
                code="implementation_failed_terminal",
                title="存在终态失败的实现任务",
                detail="有实现任务在多次重试与自动修复后仍失败，需要人工介入。",
                requires_user_input=True,
            )
        )
    if not readiness.has_intake and not readiness.repository_analysis_active:
        reasons.append(
            JourneyBlockingReason(
                code="intake_pending",
                title="正在生成项目简报",
                detail="系统会自动生成项目简报与实施计划。",
                auto_actions=["intake"],
                requires_user_input=False,
            )
        )
    return reasons


def _status(
    readiness: ReadinessSnapshot,
    decisions: list,
    blocking_reasons: list[JourneyBlockingReason],
) -> str:
    if readiness.implementation_failed_terminal or readiness.repository_analysis_failed:
        return "error"
    if any(d.decision_type in {"command_approval", "project_action_approval"} for d in decisions):
        return "waiting_approval"
    if any(
        d.decision_type in {"design_review", "batch_review", "solution_selection"}
        for d in decisions
    ):
        return "waiting_review"
    if any(reason.requires_user_input for reason in blocking_reasons):
        return "blocked"
    if (
        readiness.expansion_active
        or readiness.repository_analysis_active
        or readiness.implementation_running
        or readiness.project_action_running
        or not readiness.has_intake
    ):
        return "auto_advancing"
    return "idle"


def _recommended_actions(
    readiness: ReadinessSnapshot,
    decisions: list,
) -> list[JourneyRecommendedAction]:
    actions: list[JourneyRecommendedAction] = []
    if decisions:
        first = decisions[0]
        actions.append(
            JourneyRecommendedAction(
                title=first.title,
                description=first.recommended_action or first.summary,
                action_kind=first.decision_type,
            )
        )
        return actions
    if readiness.project_readiness == "bootstrapping":
        actions.append(
            JourneyRecommendedAction(
                title="生成项目简报",
                description="系统将根据项目目标生成简报与实施计划。",
                action_kind="intake",
            )
        )
    elif readiness.project_readiness == "context_ready":
        actions.append(
            JourneyRecommendedAction(
                title="生成系统架构设计",
                description="基于项目简报生成顶层架构设计。",
                action_kind="generate_root_scope",
            )
        )
    elif readiness.design_readiness == "implementation_ready":
        actions.append(
            JourneyRecommendedAction(
                title="生成实现计划",
                description="设计已就绪，可生成递归实现计划。",
                action_kind="preview_implementation",
            )
        )
    return actions


def _mode_hints(
    readiness: ReadinessSnapshot,
    stage: str,
    decisions: list,
) -> dict:
    novice_summary = {
        "project": "系统正在准备项目上下文。",
        "design": "正在设计系统架构，请审阅或等待细化。",
        "planning": "实现计划已生成，等待你审阅并提交执行。",
        "execution": "任务正在执行，可关注执行进展与待处理事项。",
    }.get(stage, "")
    return {
        "novice_summary": novice_summary,
        "highlight": stage,
        "pending_decision_count": len(decisions),
    }


# ── Orchestrator ──


async def start_project_journey(project_id: str) -> None:
    """项目创建后的自动推进入口。容错执行，单步失败不抛出到顶层。"""
    with SessionLocal() as db:
        project = db.get(Project, project_id)
        if not project:
            return
        try:
            await _advance_project(db, project)
        except Exception:  # noqa: BLE001 - orchestrator 不得让异常冒泡
            logger.exception("项目自动推进失败：%s", project_id)


async def _advance_project(db: Session, project: Project) -> None:
    """推进一步：优先补齐 intake，其次生成根架构设计。"""
    has_intake = (
        db.scalar(
            select(ProjectBriefRevision.id).where(
                ProjectBriefRevision.project_id == project.id
            )
        )
        is not None
    )
    if not has_intake:
        try:
            await create_intake(db, project)
            db.refresh(project)
            has_intake = True
        except Exception:  # noqa: BLE001
            logger.exception("自动生成 intake 失败：%s", project.id)
            return

    root_scope = db.scalar(
        select(DesignScope).where(
            DesignScope.project_id == project.id,
            DesignScope.parent_scope_id.is_(None),
        )
    )
    if has_intake and not root_scope:
        try:
            await generate_scope(db, project)
        except Exception:  # noqa: BLE001
            logger.exception("自动生成根架构设计失败：%s", project.id)
