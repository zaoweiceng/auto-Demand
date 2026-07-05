"""Readiness engine.

集中推导「设计驾驶舱」所需的四类语义值，前端不得自行拼装。所有判定都基于真实模型字段：
project / intake / scope 状态 / expansion / implementation batch & run / project action。
"""

from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    DesignExpansionRun,
    DesignScope,
    DesignStatus,
    ImplementationBatch,
    ImplementationRun,
    JobStatus,
    Project,
    ProjectActionRun,
    ProjectBriefRevision,
    RepositoryAnalysisRun,
)

# 处于「自动修复 / 等待后台恢复」的执行阶段，这些阶段不应视为需要用户介入的终态失败。
AUTO_RECOVERING_STAGES = {"repairing", "solution_planning"}
# 处于「等待用户显式决策」的阶段。
WAITING_SOLUTION_STAGES = {"waiting_solution", "waiting_project_action"}
WAITING_APPROVAL_STAGES = {"waiting_approval"}

ACTIVE_JOB_STATES = {JobStatus.queued, JobStatus.running}
DRAFT_BATCH_STATES = {"draft", "planning"}
ACTIVE_BATCH_STATES = {"queued", "running", "executing", "blocked"}


@dataclass
class ReadinessSnapshot:
    """携带四类语义值以及供上层聚合复用的原始事实。"""

    project_readiness: str
    design_readiness: str
    implementation_readiness: str
    execution_autonomy: str

    has_intake: bool = False
    has_root_scope: bool = False
    root_scope_approved: bool = False
    total_scopes: int = 0
    unapproved_scope_names: list[str] = field(default_factory=list)
    expansion_active: bool = False
    expansion_failed: bool = False
    has_draft_batch: bool = False
    has_active_batch: bool = False
    implementation_running: bool = False
    implementation_failed_terminal: bool = False
    project_action_running: bool = False
    repository_analysis_active: bool = False
    repository_analysis_failed: bool = False

    def as_dict(self) -> dict[str, str]:
        return {
            "project_readiness": self.project_readiness,
            "design_readiness": self.design_readiness,
            "implementation_readiness": self.implementation_readiness,
            "execution_autonomy": self.execution_autonomy,
        }


def _terminal_implementation_failed(run: ImplementationRun) -> bool:
    """判断实现任务是否真正终态失败（重试与修复均耗尽），而非自动修复中。"""
    if run.status != JobStatus.failed:
        return False
    if run.stage in AUTO_RECOVERING_STAGES or run.stage in WAITING_SOLUTION_STAGES:
        return False
    attempts_exhausted = run.attempts >= run.max_attempts
    repairs_exhausted = run.repair_attempts >= run.max_repairs
    return attempts_exhausted and repairs_exhausted


def compute_readiness(db: Session, project: Project) -> ReadinessSnapshot:
    has_intake = (
        db.scalar(
            select(ProjectBriefRevision.id).where(
                ProjectBriefRevision.project_id == project.id
            )
        )
        is not None
    )

    repository_analysis = db.scalar(
        select(RepositoryAnalysisRun)
        .where(RepositoryAnalysisRun.project_id == project.id)
        .order_by(RepositoryAnalysisRun.created_at.desc())
    )
    repository_analysis_active = bool(
        repository_analysis
        and repository_analysis.status in {"queued", "scanning", "enriching", "finalizing"}
    )
    repository_analysis_failed = bool(
        repository_analysis and repository_analysis.status in {"failed", "interrupted"}
    )

    scopes = list(
        db.scalars(
            select(DesignScope)
            .where(DesignScope.project_id == project.id)
            .order_by(DesignScope.depth, DesignScope.created_at)
        ).all()
    )
    root_scope = next((scope for scope in scopes if scope.parent_scope_id is None), None)
    root_scope_approved = bool(
        root_scope
        and root_scope.status in {DesignStatus.approved, DesignStatus.implemented}
    )
    unapproved_scope_names = [
        scope.name
        for scope in scopes
        if scope.status not in {DesignStatus.approved, DesignStatus.implemented}
    ]

    latest_expansion = db.scalar(
        select(DesignExpansionRun)
        .where(DesignExpansionRun.project_id == project.id)
        .order_by(DesignExpansionRun.created_at.desc())
    )
    expansion_active = bool(
        latest_expansion and latest_expansion.status in ACTIVE_JOB_STATES
    )
    expansion_failed = bool(
        latest_expansion and latest_expansion.status == JobStatus.failed
    )

    batches = list(
        db.scalars(
            select(ImplementationBatch).where(
                ImplementationBatch.project_id == project.id
            )
        ).all()
    )
    has_draft_batch = any(batch.status in DRAFT_BATCH_STATES for batch in batches)
    has_active_batch = any(batch.status in ACTIVE_BATCH_STATES for batch in batches)

    runs = list(
        db.scalars(
            select(ImplementationRun).where(ImplementationRun.project_id == project.id)
        ).all()
    )
    implementation_running = any(
        run.status in {JobStatus.queued, JobStatus.running} and run.job_id
        for run in runs
    )
    implementation_failed_terminal = any(
        _terminal_implementation_failed(run) for run in runs
    )

    project_actions = list(
        db.scalars(
            select(ProjectActionRun).where(ProjectActionRun.project_id == project.id)
        ).all()
    )
    project_action_running = any(
        action.status in {JobStatus.queued, JobStatus.running}
        and action.stage != "draft"
        for action in project_actions
    )

    project_readiness = _project_readiness(
        has_intake=has_intake,
        root_scope_approved=root_scope_approved,
        has_draft_batch=has_draft_batch,
        has_active_batch=has_active_batch,
        implementation_running=implementation_running,
        project_action_running=project_action_running,
    )
    design_readiness = _design_readiness(
        root_scope=root_scope,
        root_scope_approved=root_scope_approved,
        expansion_active=expansion_active,
        unapproved_scope_names=unapproved_scope_names,
    )
    implementation_readiness = _implementation_readiness(
        has_active_batch=has_active_batch,
        implementation_running=implementation_running,
        has_draft_batch=has_draft_batch,
    )

    return ReadinessSnapshot(
        project_readiness=project_readiness,
        design_readiness=design_readiness,
        implementation_readiness=implementation_readiness,
        execution_autonomy="conservative",
        has_intake=has_intake,
        has_root_scope=root_scope is not None,
        root_scope_approved=root_scope_approved,
        total_scopes=len(scopes),
        unapproved_scope_names=unapproved_scope_names,
        expansion_active=expansion_active,
        expansion_failed=expansion_failed,
        has_draft_batch=has_draft_batch,
        has_active_batch=has_active_batch,
        implementation_running=implementation_running,
        implementation_failed_terminal=implementation_failed_terminal,
        project_action_running=project_action_running,
        repository_analysis_active=repository_analysis_active,
        repository_analysis_failed=repository_analysis_failed,
    )


def _project_readiness(
    *,
    has_intake: bool,
    root_scope_approved: bool,
    has_draft_batch: bool,
    has_active_batch: bool,
    implementation_running: bool,
    project_action_running: bool,
) -> str:
    if implementation_running or project_action_running or has_active_batch:
        return "execution_active"
    if has_draft_batch:
        return "planning_ready"
    if root_scope_approved:
        return "design_active"
    if has_intake:
        return "context_ready"
    return "bootstrapping"


def _design_readiness(
    *,
    root_scope: DesignScope | None,
    root_scope_approved: bool,
    expansion_active: bool,
    unapproved_scope_names: list[str],
) -> str:
    if not root_scope or not root_scope_approved or expansion_active:
        return "exploring"
    if unapproved_scope_names:
        return "structurally_stable"
    return "implementation_ready"


def _implementation_readiness(
    *,
    has_active_batch: bool,
    implementation_running: bool,
    has_draft_batch: bool,
) -> str:
    if has_active_batch or implementation_running:
        return "ready"
    if has_draft_batch:
        return "draft_ready"
    return "not_ready"
