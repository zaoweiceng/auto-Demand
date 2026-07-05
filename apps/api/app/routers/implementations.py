import asyncio
import json
from collections import deque
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.db import SessionLocal, get_db
from app.events import event_bus
from app.models import (
    ActionRequest,
    ChangeSetPlanRevision,
    CommandRun,
    DesignExpansionRun,
    DesignScope,
    DesignStatus,
    ImplementationBatch,
    ImplementationCommandApproval,
    ImplementationDependency,
    ImplementationRepairRound,
    ImplementationRun,
    Job,
    JobStatus,
    Project,
    ProjectActionRun,
    ProjectChangeSet,
)
from app.schemas import (
    ActionRequestRead,
    ImplementationAutoReviewUpdate,
    ImplementationBatchPreviewRequest,
    ImplementationBatchRead,
    ImplementationBatchRegenerateRequest,
    ImplementationCommandRevisionRequest,
    ImplementationPlan,
    ImplementationQueueUpdate,
    ImplementationRunRead,
    ImplementationSolutionSelection,
    ImplementationTaskRead,
    JobRead,
    OperationLogWrite,
    ProjectActionPlan,
    ValidationSpec,
)
from app.services.action_requests import (
    create_action_request,
    launch_action_request,
    publish_action_request,
)
from app.services.app_settings import command_auto_review_default
from app.services.change_sets import ensure_baseline_change_set
from app.services.implementation import (
    TaskBoundaryViolation,
    analyze_implementation_impact,
    assess_command_risks,
    auto_review_pending_commands,
    command_hash,
    create_repair_round,
    execute_implementation,
    fallback_boundary_solution_options,
    generate_directed_repair_plan,
    generate_implementation_plan,
    generate_revised_command,
    plan_fingerprint,
    precompute_batch_dependency_baseline,
    preview_implementation,
    refresh_batch_status,
    refresh_dependent_jobs,
    validate_repair_plan,
)
from app.services.project_actions import (
    generate_project_action_plan,
    launch_project_action,
    source_fingerprint,
)
from app.services.project_contracts import ensure_project_contract

router = APIRouter(tags=["implementation"])
running_tasks: dict[str, asyncio.Task] = {}
queue_worker_task: asyncio.Task | None = None


def launch(run_id: str | None = None) -> None:
    del run_id
    ensure_queue_worker()


def ensure_queue_worker() -> None:
    global queue_worker_task
    if not queue_worker_task or queue_worker_task.done():
        queue_worker_task = asyncio.create_task(process_implementation_queue())


async def process_implementation_queue() -> None:
    while True:
        run_id = next_queued_run_id()
        if not run_id:
            await asyncio.sleep(1)
            continue
        task = asyncio.create_task(execute_implementation(run_id))
        running_tasks[run_id] = task
        try:
            try:
                await task
            except asyncio.CancelledError:
                pass
        finally:
            running_tasks.pop(run_id, None)
        if should_auto_retry(run_id):
            continue


def next_queued_run_id() -> str | None:
    with SessionLocal() as db:
        candidates = list(
            db.scalars(
                select(ImplementationRun)
                .join(Job, ImplementationRun.job_id == Job.id)
                .where(
                    ImplementationRun.status == JobStatus.queued,
                    Job.status == JobStatus.queued,
                )
                .order_by(
                    ImplementationRun.priority.desc(),
                    ImplementationRun.created_at.asc(),
                )
            ).all()
        )
        run = None
        for candidate in candidates:
            # git_workspace 有更高优先级：存在清理任务时跳过同项目的实现任务
            has_git_workspace = db.scalar(
                select(ProjectActionRun).where(
                    ProjectActionRun.project_id == candidate.project_id,
                    ProjectActionRun.action_type == "git_workspace",
                    ProjectActionRun.status.in_([JobStatus.queued, JobStatus.running]),
                    ProjectActionRun.stage != "draft",
                ).exists().select()
            )
            if has_git_workspace:
                continue
            project_actions = list(
                db.scalars(
                    select(ProjectActionRun).where(
                        ProjectActionRun.project_id == candidate.project_id,
                        ProjectActionRun.status.in_([JobStatus.queued, JobStatus.running]),
                        ProjectActionRun.stage != "draft",
                    )
                ).all()
            )
            blocks_candidate = False
            for project_action in project_actions:
                project_job = db.get(Job, project_action.job_id) if project_action.job_id else None
                result = (
                    project_job.result
                    if project_job and isinstance(project_job.result, dict)
                    else {}
                )
                if result.get("upgraded_from_implementation_id"):
                    blocks_candidate = True
                    break
                if project_action.created_at <= candidate.created_at:
                    blocks_candidate = True
                    break
            if blocks_candidate:
                continue
            dependency_ids = list(
                db.scalars(
                    select(ImplementationDependency.depends_on_id).where(
                        ImplementationDependency.implementation_id == candidate.id
                    )
                ).all()
            )
            if not dependency_ids:
                run = candidate
                break
            statuses = list(
                db.scalars(
                    select(ImplementationRun.status).where(ImplementationRun.id.in_(dependency_ids))
                ).all()
            )
            # 失败和取消是终态，不再阻塞依赖者
            if statuses and all(
                status in {JobStatus.completed, JobStatus.failed, JobStatus.cancelled} for status in statuses
            ):
                run = candidate
                break
        if not run:
            return None
        run.attempts += 1
        job = db.get(Job, run.job_id) if run.job_id else None
        if job:
            job.message = f"组件实现任务准备执行（第 {run.attempts}/{run.max_attempts} 次）"
        db.commit()
        return run.id


def should_auto_retry(run_id: str) -> bool:
    with SessionLocal() as db:
        run = db.get(ImplementationRun, run_id)
        if not run or run.status != JobStatus.failed:
            return False
        job = db.get(Job, run.job_id) if run.job_id else None
        result = job.result if job and isinstance(job.result, dict) else {}
        if run.last_failure or run.repair_attempts:
            return False
        if result.get("preflight") in {
            "dirty_worktree",
            "initialization_failed",
            "integration_dirty_worktree",
        }:
            return False
        if run.attempts >= run.max_attempts:
            return False
        run.status = JobStatus.queued
        if job:
            job.status = JobStatus.queued
            job.progress = 0
            job.error = None
            job.message = "实现任务自动重试已排队"
            job.result = result | {"auto_retry": True}
        db.commit()
        if job:
            serialized = JobRead.model_validate(job).model_dump(mode="json")
            try:
                asyncio.create_task(event_bus.publish({"type": "job.updated", "job": serialized}))
            except RuntimeError:
                pass
        return True


def reset_run_for_queue(run: ImplementationRun, job: Job | None, message: str) -> None:
    run.status = JobStatus.queued
    run.stage = "queued"
    run.attempts = 0
    if job:
        job.status = JobStatus.queued
        job.progress = 0
        job.error = None
        job.message = message
        job.result = {
            "run_id": run.id,
            "scope_id": run.scope_id,
            **({"batch_id": run.batch_id} if run.batch_id else {}),
        }


def collect_scope_subtree(db: Session, root: DesignScope) -> list[DesignScope]:
    result: list[DesignScope] = []
    queue = deque([root])
    while queue:
        current = queue.popleft()
        result.append(current)
        queue.extend(
            db.scalars(
                select(DesignScope)
                .where(DesignScope.parent_scope_id == current.id)
                .order_by(DesignScope.created_at)
            ).all()
        )
    return result


def serialize_implementation_batch(
    db: Session,
    batch: ImplementationBatch,
) -> ImplementationBatchRead:
    runs = list(
        db.scalars(
            select(ImplementationRun)
            .join(DesignScope, ImplementationRun.scope_id == DesignScope.id)
            .where(ImplementationRun.batch_id == batch.id)
            .order_by(DesignScope.depth.desc(), ImplementationRun.created_at)
        ).all()
    )
    dependencies = list(
        db.scalars(
            select(ImplementationDependency).where(ImplementationDependency.batch_id == batch.id)
        ).all()
    )
    return ImplementationBatchRead(
        id=batch.id,
        project_id=batch.project_id,
        root_scope_id=batch.root_scope_id,
        status=batch.status,
        design_snapshot=dict(batch.design_snapshot or {}),
        impact_analysis=dict(batch.impact_analysis or {}),
        contract_fingerprint=batch.contract_fingerprint,
        change_set_id=batch.change_set_id,
        tasks=[serialize_workbench_task(db, run) for run in runs],
        dependencies=[
            {
                "implementation_id": item.implementation_id,
                "depends_on_id": item.depends_on_id,
            }
            for item in dependencies
        ],
        created_at=batch.created_at,
        updated_at=batch.updated_at,
    )


def save_change_set_plan_revision(
    db: Session,
    batch: ImplementationBatch,
    instruction: str,
) -> ImplementationBatchRead:
    serialized = serialize_implementation_batch(db, batch)
    if not batch.change_set_id:
        return serialized
    change_set = db.get(ProjectChangeSet, batch.change_set_id)
    if not change_set:
        return serialized
    latest_revision = db.scalar(
        select(func.max(ChangeSetPlanRevision.revision)).where(
            ChangeSetPlanRevision.change_set_id == change_set.id
        )
    )
    revision = int(latest_revision or 0) + 1
    payload = serialized.model_dump(mode="json")
    plan_revision = ChangeSetPlanRevision(
        change_set_id=change_set.id,
        parent_id=change_set.current_plan_revision_id,
        revision=revision,
        instruction=instruction,
        plan=payload,
    )
    db.add(plan_revision)
    db.flush()
    change_set.implementation_plan = payload
    change_set.implementation_plan_revision = revision
    change_set.current_plan_revision_id = plan_revision.id
    db.commit()
    return serialized


def cleanup_draft_implementation_batch(db: Session, batch: ImplementationBatch) -> None:
    db.rollback()
    persisted_batch = db.get(ImplementationBatch, batch.id)
    if not persisted_batch:
        return
    runs = list(
        db.scalars(
            select(ImplementationRun).where(ImplementationRun.batch_id == persisted_batch.id)
        ).all()
    )
    for run in runs:
        db.delete(run)
    db.delete(persisted_batch)
    db.commit()


def clear_batch_preview_runs(db: Session, batch: ImplementationBatch) -> None:
    dependencies = list(
        db.scalars(
            select(ImplementationDependency).where(ImplementationDependency.batch_id == batch.id)
        ).all()
    )
    for dependency in dependencies:
        db.delete(dependency)
    runs = list(
        db.scalars(select(ImplementationRun).where(ImplementationRun.batch_id == batch.id)).all()
    )
    for run in runs:
        db.delete(run)


def queue_batch_runs(
    db: Session,
    batch: ImplementationBatch,
    runs: list[ImplementationRun],
) -> int:
    queued = 0
    for run in runs:
        if run.job_id:
            continue
        job = Job(
            project_id=run.project_id,
            kind="implementation",
            status=JobStatus.queued,
            progress=0,
            message="递归实现任务已排队，等待子级依赖完成",
            result={
                "run_id": run.id,
                "scope_id": run.scope_id,
                "batch_id": batch.id,
            },
        )
        db.add(job)
        db.flush()
        run.job_id = job.id
        reset_run_for_queue(run, job, "递归实现任务已排队")
        queued += 1
    return queued


def collect_batch_dependency_closure(
    db: Session,
    batch: ImplementationBatch,
    root_run: ImplementationRun,
) -> list[ImplementationRun]:
    runs = {
        run.id: run
        for run in db.scalars(
            select(ImplementationRun).where(ImplementationRun.batch_id == batch.id)
        ).all()
    }
    dependencies: dict[str, set[str]] = {}
    for dependency in db.scalars(
        select(ImplementationDependency).where(ImplementationDependency.batch_id == batch.id)
    ).all():
        dependencies.setdefault(dependency.implementation_id, set()).add(dependency.depends_on_id)
    selected: list[ImplementationRun] = []
    visited: set[str] = set()
    pending = [root_run.id]
    while pending:
        run_id = pending.pop()
        if run_id in visited:
            continue
        visited.add(run_id)
        run = runs.get(run_id)
        if not run:
            continue
        selected.append(run)
        pending.extend(dependencies.get(run_id, set()))
    return selected


def all_batch_runs_submitted(db: Session, batch: ImplementationBatch) -> bool:
    runs = list(
        db.scalars(select(ImplementationRun).where(ImplementationRun.batch_id == batch.id)).all()
    )
    return bool(runs) and all(run.job_id or run.status == JobStatus.completed for run in runs)


def unresolved_boundary_runs(runs: list[ImplementationRun]) -> list[ImplementationRun]:
    return [
        run
        for run in runs
        if run.stage in {"waiting_solution", "solution_planning", "waiting_project_action"}
    ]


def _lineage_related(parent_of: dict[str, str | None], scope_a: str, scope_b: str) -> bool:
    """两个 scope 是否互为祖先-后代（含自身）。递归设计中祖先聚合子树接口是合法的。"""
    if scope_a == scope_b:
        return True

    def is_ancestor(ancestor_id: str, node_id: str) -> bool:
        current = parent_of.get(node_id)
        visited: set[str] = set()
        while current and current not in visited:
            if current == ancestor_id:
                return True
            visited.add(current)
            current = parent_of.get(current)
        return False

    return is_ancestor(scope_a, scope_b) or is_ancestor(scope_b, scope_a)


def genuine_public_contract_collisions(
    providers_by_interface: dict[str, list[str]],
    parent_of: dict[str, str | None],
) -> list[str]:
    """返回真正需要人工协调的公共契约冲突 interface_id。

    仅当同一契约被「互不为祖先」的无关层级（兄弟/跨分支）同时 provides 时才算冲突；
    祖先-后代同时提供是递归聚合的合法情形（父子依赖边 + 共享文件写入串行化已定序）。
    """
    collisions: list[str] = []
    for interface_id, provider_scope_ids in providers_by_interface.items():
        unique_providers = list(dict.fromkeys(provider_scope_ids))
        if len(unique_providers) <= 1:
            continue
        has_unrelated_pair = any(
            not _lineage_related(parent_of, unique_providers[i], unique_providers[j])
            for i in range(len(unique_providers))
            for j in range(i + 1, len(unique_providers))
        )
        if has_unrelated_pair:
            collisions.append(interface_id)
    return collisions


def batch_coordination_conflicts(db: Session, batch: ImplementationBatch) -> list[str]:
    impact_analysis = batch.impact_analysis if isinstance(batch.impact_analysis, dict) else {}
    conflicts = [
        str(item) for item in (impact_analysis.get("coordination_conflicts") or []) if str(item)
    ]
    if not conflicts:
        return []
    # 血缘感知重算：过滤掉「祖先-后代同时提供同一公共契约」这类历史误报，
    # 保留依赖循环及无关层级的真实冲突。仅重算 "公共契约 X" 前缀项。
    prefix = "公共契约 "
    contract_entries = [item for item in conflicts if item.startswith(prefix)]
    if not contract_entries:
        return conflicts
    runs = list(
        db.scalars(select(ImplementationRun).where(ImplementationRun.batch_id == batch.id)).all()
    )
    providers_by_interface: dict[str, list[str]] = {}
    for run in runs:
        try:
            plan = ImplementationPlan.model_validate(run.plan)
        except Exception:
            continue
        for provided in plan.provides:
            providers_by_interface.setdefault(provided.interface_id, []).append(run.scope_id)
    scope_ids = {run.scope_id for run in runs}
    parent_of = {
        scope.id: scope.parent_scope_id
        for scope in db.scalars(
            select(DesignScope).where(DesignScope.id.in_(scope_ids))
        ).all()
    }
    genuine = {
        f"{prefix}{interface_id}"
        for interface_id in genuine_public_contract_collisions(providers_by_interface, parent_of)
    }
    return [
        item
        for item in conflicts
        if not item.startswith(prefix) or item in genuine
    ]


def add_batch_dependency(
    db: Session,
    batch: ImplementationBatch,
    implementation_id: str,
    depends_on_id: str,
    existing_dependencies: set[tuple[str, str]],
) -> None:
    if implementation_id == depends_on_id:
        return
    pair = (implementation_id, depends_on_id)
    if pair in existing_dependencies:
        return
    db.add(
        ImplementationDependency(
            batch_id=batch.id,
            implementation_id=implementation_id,
            depends_on_id=depends_on_id,
        )
    )
    existing_dependencies.add(pair)


def run_scope_names(db: Session, runs: list[ImplementationRun]) -> list[str]:
    names: list[str] = []
    for run in runs:
        scope = db.get(DesignScope, run.scope_id)
        names.append(scope.name if scope else run.summary)
    return names


def boundary_placeholder_plan(scope: DesignScope, failure: dict[str, object]) -> dict[str, object]:
    return ImplementationPlan(
        title=f"{scope.name} 边界处理",
        summary=str(failure.get("message") or "当前计划需要先处理任务边界"),
        files=[],
        validation={
            "mode": "component",
            "commands": [],
            "test_paths": [],
            "owned_paths": [],
            "interface_ids": [],
        },
        owned_paths=[],
    ).model_dump()


def create_boundary_preview_run(
    db: Session,
    project: Project,
    scope: DesignScope,
    batch: ImplementationBatch,
    failure: dict[str, object],
) -> ImplementationRun:
    solutions = fallback_boundary_solution_options(failure)
    plan = boundary_placeholder_plan(scope, failure)
    run = ImplementationRun(
        project_id=project.id,
        scope_id=scope.id,
        batch_id=batch.id,
        status=JobStatus.interrupted,
        stage="waiting_solution",
        design_revision=scope.revision,
        plan_type="full" if scope.implemented_revision is None else "incremental",
        plan=plan,
        summary=f"{scope.name} 需要处理任务边界",
        last_failure=failure,
        solution_options=solutions.model_dump()["options"],
        contract_fingerprint=batch.contract_fingerprint,
        plan_fingerprint=plan_fingerprint(plan),
        auto_command_review=command_auto_review_default(db),
    )
    db.add(run)
    db.flush()
    return run


def collect_scope_expansion_branch_ids(db: Session, root: DesignScope) -> set[str]:
    """收集与 root 子树相关的 scope id（root、祖先、子树），用于查找相关递归细化任务。"""
    scopes = collect_scope_subtree(db, root)
    branch_ids = {root.id}
    parent_id = root.parent_scope_id
    while parent_id:
        branch_ids.add(parent_id)
        parent = db.get(DesignScope, parent_id)
        parent_id = parent.parent_scope_id if parent else None
    branch_ids.update(scope.id for scope in scopes)
    return branch_ids


def latest_expansion_for_scope(db: Session, scope: DesignScope) -> DesignExpansionRun | None:
    branch_ids = collect_scope_expansion_branch_ids(db, scope)
    return db.scalar(
        select(DesignExpansionRun)
        .where(DesignExpansionRun.root_scope_id.in_(branch_ids))
        .order_by(DesignExpansionRun.created_at.desc())
    )


def compute_scope_task_readiness(
    scope: DesignScope,
    latest_expansion: DesignExpansionRun | None,
) -> tuple[str, str | None, str | None]:
    """计算单个设计层级作为实现任务的就绪标签。

    返回 (readiness, block_reason, next_action)：
    - ready：已确认（approved/implemented），可直接实现
    - draft_only：结构稳定但尚未确认，可以草案形式纳入计划
    - blocked_by_design：真正被设计卡住（如该分支正在递归细化，或设计已过期）
    """
    if latest_expansion and latest_expansion.status in {JobStatus.queued, JobStatus.running}:
        return (
            "blocked_by_design",
            "该设计分支正在递归细化，完成后即可实现",
            "wait_expansion",
        )
    if scope.status in {DesignStatus.approved, DesignStatus.implemented}:
        return "ready", None, None
    if scope.status == DesignStatus.stale:
        return (
            "blocked_by_design",
            "该层级设计已过期，需要重新确认后才能实现",
            "approve_scope",
        )
    if scope.status == DesignStatus.failed:
        return (
            "blocked_by_design",
            "该层级设计处于失败状态，需要重新设计",
            "redesign",
        )
    # draft / awaiting_approval：结构可用，可作为草案纳入
    return (
        "draft_only",
        "该层级尚未确认，将以草案形式纳入实现计划",
        "approve_scope",
    )


def ensure_scope_ready_for_implementation_preview(
    db: Session,
    root: DesignScope,
) -> tuple[Project, list[DesignScope]]:
    """收集子树用于预览实现计划。不再因细化未完成或存在未确认子级而整体 409，
    而是照常返回子树，由调用方按每个层级计算 readiness 标签。"""
    project = db.get(Project, root.project_id)
    if not project:
        raise HTTPException(404, "未找到项目")
    scopes = collect_scope_subtree(db, root)
    return project, scopes


def batch_design_snapshot(scopes: list[DesignScope]) -> dict[str, object]:
    return {
        "scopes": [
            {
                "scope_id": scope.id,
                "parent_scope_id": scope.parent_scope_id,
                "name": scope.name,
                "revision": scope.revision,
            }
            for scope in scopes
        ]
    }


async def publish_job_update(job: Job) -> None:
    await event_bus.publish({"type": "job.updated", "job": JobRead.model_validate(job).model_dump(mode="json")})


def preview_job_batch_id(job: Job) -> str | None:
    result = job.result if isinstance(job.result, dict) else {}
    return result.get("batch_id")


def active_preview_job_for_batch(db: Session, batch: ImplementationBatch) -> Job | None:
    jobs = list(
        db.scalars(
            select(Job)
            .where(
                Job.project_id == batch.project_id,
                Job.kind == "implementation_preview",
                Job.status.in_([JobStatus.queued, JobStatus.running]),
            )
            .order_by(Job.created_at.desc())
        ).all()
    )
    return next((job for job in jobs if preview_job_batch_id(job) == batch.id), None)


def create_preview_job(db: Session, batch: ImplementationBatch, *, retry: bool = False) -> Job:
    job = Job(
        project_id=batch.project_id,
        kind="implementation_preview",
        status=JobStatus.running,
        progress=1,
        message="递归实现计划重新生成已排队" if retry else "递归实现计划生成已排队",
        result={
            "batch_id": batch.id,
            "scope_id": batch.root_scope_id,
            **({"retry": True} if retry else {}),
        },
    )
    db.add(job)
    return job


def _preview_run_reusable(run: ImplementationRun, scope: DesignScope) -> bool:
    """判断已存在的 preview run 是否可在断点续跑时直接复用。

    仅当设计未变（design_revision 与 scope.revision 一致）、非边界占位
    （stage != waiting_solution）且已生成有效计划（plan 非空）时复用。
    """
    if run.design_revision != scope.revision:
        return False
    if run.stage == "waiting_solution":
        return False
    return bool(run.plan)


async def build_implementation_batch_preview(
    batch_id: str,
    instruction: str,
    job_id: str | None = None,
) -> None:
    with SessionLocal() as db:
        batch = db.get(ImplementationBatch, batch_id)
        if not batch:
            return
        job = db.get(Job, job_id) if job_id else None
        root = db.get(DesignScope, batch.root_scope_id)
        if not root:
            if job:
                job.status = JobStatus.failed
                job.error = "未找到设计层级"
            batch.status = "failed"
            batch.impact_analysis = {"summary": "未找到设计层级", "affected": []}
            db.commit()
            if job:
                await publish_job_update(job)
            return
        try:
            project, scopes = ensure_scope_ready_for_implementation_preview(db, root)
            if job:
                job.status = JobStatus.running
                job.progress = 10
                job.message = "正在分析设计子树与实现影响范围"
                db.commit()
                await publish_job_update(job)
            analysis = await analyze_implementation_impact(db, project, scopes)
            contract = ensure_project_contract(db, project)
            ensure_baseline_change_set(db, project)
            affected_ids = {item.scope_id for item in analysis.affected}
            for scope in scopes:
                if (
                    scope.id not in affected_ids
                    and scope.implemented_revision is not None
                    and scope.revision == scope.implemented_revision
                ):
                    scope.implementation_status = "up_to_date"
            batch.design_snapshot = batch_design_snapshot(scopes)
            impact_analysis_snapshot = analysis.model_dump()
            impact_analysis_snapshot["preview_instruction"] = instruction
            batch.impact_analysis = impact_analysis_snapshot
            batch.contract_fingerprint = contract.fingerprint
            db.commit()
            if job:
                job.progress = 25
                job.message = "正在为受影响层级生成实现计划"
                db.commit()
                await publish_job_update(job)

            runs_by_scope: dict[str, ImplementationRun] = {}
            boundary_failures: list[dict[str, object]] = []
            reasons = {item.scope_id: item.reason for item in analysis.affected}
            affected_scopes = [
                scope
                for scope in sorted(scopes, key=lambda item: item.depth, reverse=True)
                if scope.id in affected_ids
            ]
            total_affected = len(affected_scopes)
            # 断点续跑：加载该 batch 已生成的 runs，设计未变的层级直接复用，
            # 只对缺失 / 过期 / 边界占位的层级重新调用 LLM。
            existing_runs = {
                run.scope_id: run
                for run in db.scalars(
                    select(ImplementationRun).where(ImplementationRun.batch_id == batch.id)
                ).all()
            }
            # 依赖基线在同一 batch 内对所有 scope 基本一致（同一仓库快照）；
            # 提前计算一次并复用，避免每个 scope 重复扫仓库 + LLM 调用。
            precomputed_dependency_baseline: dict[str, object] | None = None
            if total_affected:
                precomputed_dependency_baseline = (
                    await precompute_batch_dependency_baseline(db, project)
                )
            reused_count = 0
            for done, scope in enumerate(affected_scopes, start=1):
                # 协作式取消：用户在执行/队列面板点击「取消生成」后，dismiss_preview_job
                # 会把 job.status 置为 cancelled；此处在每个 scope 边界检查并及时收尾。
                if job:
                    db.refresh(job)
                    if job.status == JobStatus.cancelled:
                        clear_batch_preview_runs(db, batch)
                        batch.status = "failed"
                        batch.impact_analysis = {
                            "summary": "用户已取消递归实现计划生成。",
                            "affected": [],
                            "error": "cancelled",
                        }
                        db.commit()
                        await publish_workbench_update(batch.project_id)
                        return
                reusable = existing_runs.get(scope.id)
                if reusable is not None and _preview_run_reusable(reusable, scope):
                    runs_by_scope[scope.id] = reusable
                    reused_count += 1
                    if job:
                        job.progress = 25 + int(43 * done / max(total_affected, 1))
                        job.message = (
                            f"已保留实现计划（{done}/{total_affected}）：{scope.name}"
                        )
                        db.commit()
                        await publish_job_update(job)
                    continue
                # 过期 / 边界占位的旧 run 先删除，避免同一 scope 出现重复 run。
                if reusable is not None:
                    db.delete(reusable)
                    db.flush()
                    existing_runs.pop(scope.id, None)
                try:
                    run = await preview_implementation(
                        db,
                        project,
                        scope,
                        "\n".join(
                            part
                            for part in [
                                instruction.strip(),
                                f"影响分析：{reasons.get(scope.id, '')}",
                            ]
                            if part
                        ),
                        batch_id=batch.id,
                        force_new=True,
                        precomputed_dependency_baseline=precomputed_dependency_baseline,
                    )
                except TaskBoundaryViolation as exc:
                    failure = {
                        **exc.failure,
                        "scope_id": scope.id,
                        "scope_name": scope.name,
                    }
                    run = create_boundary_preview_run(db, project, scope, batch, failure)
                    boundary_failures.append(failure)
                runs_by_scope[scope.id] = run
                if job:
                    job.progress = 25 + int(43 * done / max(total_affected, 1))
                    job.message = (
                        f"正在生成实现计划（{done}/{total_affected}）：{scope.name}"
                    )
                    db.commit()
                    await publish_job_update(job)
            if job:
                job.progress = 70
                job.message = "正在校验实现计划边界与依赖顺序"
                db.commit()
                await publish_job_update(job)
            existing_dependencies = {
                (item.implementation_id, item.depends_on_id)
                for item in db.scalars(
                    select(ImplementationDependency).where(
                        ImplementationDependency.batch_id == batch.id
                    )
                ).all()
            }
            for scope_id_value, run in runs_by_scope.items():
                for child in scopes:
                    if child.parent_scope_id == scope_id_value and child.id in runs_by_scope:
                        add_batch_dependency(
                            db,
                            batch,
                            run.id,
                            runs_by_scope[child.id].id,
                            existing_dependencies,
                        )
            file_owners: dict[str, str] = {}
            file_writers: dict[str, list[str]] = {}
            providers: dict[str, str] = {}
            providers_by_interface: dict[str, list[str]] = {}
            plans: dict[str, ImplementationPlan] = {}
            for scope_id_value, run in runs_by_scope.items():
                plan = ImplementationPlan.model_validate(run.plan)
                plans[scope_id_value] = plan
                for item in plan.files:
                    path = str(item.get("path") or "")
                    if not path:
                        continue
                    file_writers.setdefault(path, []).append(scope_id_value)
                    previous = file_owners.get(path)
                    if previous and previous != scope_id_value:
                        continue
                    file_owners[path] = scope_id_value
                for provided in plan.provides:
                    interface_id = provided.interface_id
                    providers_by_interface.setdefault(interface_id, []).append(scope_id_value)
                    providers[interface_id] = scope_id_value
            # 血缘感知的公共契约冲突检测：递归设计中，祖先层级会聚合其子树的接口，
            # 因此「祖先-后代」同时 provides 同一契约是合法的（父子依赖边 + 共享文件写入
            # 串行化已保证执行顺序）。只有互不为祖先的无关层级（兄弟/跨分支）同时提供
            # 同一公共契约，才是需要人工协调的真实冲突。
            parent_of = {scope.id: scope.parent_scope_id for scope in scopes}
            coordination_conflicts = sorted(
                {
                    f"公共契约 {interface_id}"
                    for interface_id in genuine_public_contract_collisions(
                        providers_by_interface, parent_of
                    )
                }
            )

            def dependency_reaches(start: str, target: str) -> bool:
                edges: dict[str, set[str]] = {}
                for implementation_id, depends_on_id in existing_dependencies:
                    edges.setdefault(implementation_id, set()).add(depends_on_id)
                pending = [start]
                visited: set[str] = set()
                while pending:
                    current = pending.pop()
                    if current == target:
                        return True
                    if current in visited:
                        continue
                    visited.add(current)
                    pending.extend(edges.get(current, set()))
                return False

            scope_order = {
                scope.id: index
                for index, scope in enumerate(
                    sorted(scopes, key=lambda item: (-item.depth, item.created_at))
                )
            }
            serialized_paths: list[str] = []
            for path, writer_scope_ids in file_writers.items():
                ordered_scope_ids = sorted(
                    dict.fromkeys(writer_scope_ids),
                    key=lambda scope_id_value: scope_order.get(scope_id_value, 0),
                )
                if len(ordered_scope_ids) <= 1:
                    continue
                serialized_paths.append(path)
                for previous_scope_id, next_scope_id in zip(
                    ordered_scope_ids,
                    ordered_scope_ids[1:],
                    strict=False,
                ):
                    previous_run_id = runs_by_scope[previous_scope_id].id
                    next_run_id = runs_by_scope[next_scope_id].id
                    if dependency_reaches(next_run_id, previous_run_id):
                        continue
                    if dependency_reaches(previous_run_id, next_run_id):
                        add_batch_dependency(
                            db,
                            batch,
                            previous_run_id,
                            next_run_id,
                            existing_dependencies,
                        )
                    else:
                        add_batch_dependency(
                            db,
                            batch,
                            next_run_id,
                            previous_run_id,
                            existing_dependencies,
                        )

            dependency_conflicts: list[str] = []
            for consumer_scope_id, plan in plans.items():
                consumer = runs_by_scope[consumer_scope_id]
                for required in plan.requires:
                    provider_scope_id = required.owner_scope_id or providers.get(required.interface_id)
                    if not provider_scope_id or provider_scope_id == consumer_scope_id:
                        continue
                    provider = runs_by_scope.get(provider_scope_id)
                    if not provider:
                        continue
                    pair = (consumer.id, provider.id)
                    if pair not in existing_dependencies:
                        if dependency_reaches(provider.id, consumer.id):
                            dependency_conflicts.append(required.interface_id)
                            continue
                        add_batch_dependency(
                            db,
                            batch,
                            consumer.id,
                            provider.id,
                            existing_dependencies,
                        )
            if dependency_conflicts:
                coordination_conflicts.extend(
                    f"公共契约依赖循环 {item}" for item in sorted(set(dependency_conflicts))
                )
            if boundary_failures or coordination_conflicts or serialized_paths:
                impact_analysis = dict(batch.impact_analysis or {})
                summary_parts = [impact_analysis.get("summary") or "递归实现计划已生成"]
                if boundary_failures:
                    summary_parts.append(f"{len(boundary_failures)} 个层级需要先处理任务边界")
                    impact_analysis["boundary_failures"] = boundary_failures
                if coordination_conflicts:
                    summary_parts.append(
                        f"{len(coordination_conflicts)} 项公共契约或依赖顺序冲突需在实施前协调"
                    )
                    impact_analysis["coordination_conflicts"] = coordination_conflicts
                if serialized_paths:
                    summary_parts.append(
                        f"{len(serialized_paths)} 个共享文件写入已自动串行化执行"
                    )
                    impact_analysis["serialized_write_paths"] = serialized_paths
                impact_analysis["summary"] = "；".join(summary_parts) + "。"
                batch.impact_analysis = impact_analysis
            batch.status = "draft" if runs_by_scope else "completed"
            if not runs_by_scope:
                root_scope = db.get(DesignScope, batch.root_scope_id)
                if root_scope and root_scope.status != DesignStatus.implemented:
                    root_scope.status = DesignStatus.implemented
                    root_scope.implementation_status = "up_to_date"
                    root_scope.implemented_revision = root_scope.revision
            db.commit()
            save_change_set_plan_revision(db, batch, instruction)
            if job:
                job.status = JobStatus.completed
                job.progress = 100
                reused_suffix = (
                    f"（其中 {reused_count} 个层级复用了此前已生成的计划）"
                    if reused_count
                    else ""
                )
                job.message = (
                    (
                        f"递归实现计划已生成，共 {len(runs_by_scope)} 个层级任务，"
                        f"{len(boundary_failures)} 个需先处理边界方案，"
                        f"{len(coordination_conflicts)} 项公共契约冲突需实施前协调"
                        f"{reused_suffix}"
                    )
                    if boundary_failures or coordination_conflicts
                    else f"递归实现计划已生成，共 {len(runs_by_scope)} 个层级任务{reused_suffix}"
                    if runs_by_scope
                    else "当前设计子树无需新增实现任务"
                )
                job.result = {
                    "batch_id": batch.id,
                    "scope_id": batch.root_scope_id,
                    "tasks": len(runs_by_scope),
                }
                db.commit()
                await publish_job_update(job)
            await publish_workbench_update(batch.project_id)
        except Exception as exc:
            db.rollback()
            batch = db.get(ImplementationBatch, batch_id)
            if batch:
                clear_batch_preview_runs(db, batch)
                batch.status = "failed"
                batch.impact_analysis = {
                    "summary": f"递归实现计划生成失败：{exc}",
                    "affected": [],
                    "error": str(exc),
                }
            if job:
                job.status = JobStatus.failed
                job.progress = 100
                job.message = "递归实现计划生成失败"
                job.error = str(exc)
            db.commit()
            if job:
                await publish_job_update(job)
            if batch:
                await publish_workbench_update(batch.project_id)


@router.post(
    "/scopes/{scope_id}/implementation-batches/preview",
    response_model=ImplementationBatchRead,
)
async def preview_implementation_batch(
    scope_id: str,
    payload: ImplementationBatchPreviewRequest,
    db: Session = Depends(get_db),
) -> ImplementationBatchRead:
    root = db.get(DesignScope, scope_id)
    if not root:
        raise HTTPException(404, "未找到设计层级")
    project, scopes = ensure_scope_ready_for_implementation_preview(db, root)
    existing = db.scalar(
        select(ImplementationBatch)
        .where(
            ImplementationBatch.root_scope_id == root.id,
            ImplementationBatch.status == "planning",
        )
        .order_by(ImplementationBatch.updated_at.desc())
    )
    if existing:
        if active_preview_job_for_batch(db, existing):
            return serialize_implementation_batch(db, existing)
        clear_batch_preview_runs(db, existing)
        existing.status = "failed"
        existing.impact_analysis = {
            "summary": "递归实现计划生成中断，可重新生成。",
            "affected": [],
            "error": "未找到正在运行的计划生成任务",
        }
        db.commit()
        return serialize_implementation_batch(db, existing)
    ensure_baseline_change_set(db, project)
    batch = ImplementationBatch(
        project_id=project.id,
        root_scope_id=root.id,
        change_set_id=project.current_change_set_id,
        status="planning",
        design_snapshot=batch_design_snapshot(scopes),
        impact_analysis={
            "summary": "正在生成递归实现计划",
            "affected": [],
        },
    )
    db.add(batch)
    db.flush()
    job = create_preview_job(db, batch)
    db.commit()
    db.refresh(batch)
    db.refresh(job)
    asyncio.create_task(build_implementation_batch_preview(batch.id, payload.instruction, job.id))
    await publish_job_update(job)
    return serialize_implementation_batch(db, batch)


@router.post(
    "/implementation-batches/{batch_id}/retry-preview",
    response_model=ImplementationBatchRead,
)
async def retry_implementation_batch_preview(
    batch_id: str,
    payload: ImplementationBatchRegenerateRequest,
    db: Session = Depends(get_db),
) -> ImplementationBatchRead:
    batch = db.get(ImplementationBatch, batch_id)
    if not batch:
        raise HTTPException(404, "未找到递归实现批次")
    if batch.status not in {"failed", "planning", "blocked"}:
        raise HTTPException(409, "只有失败或中断的递归实现计划可以重新生成")
    if batch.status == "planning":
        if active_preview_job_for_batch(db, batch):
            return serialize_implementation_batch(db, batch)
    root = db.get(DesignScope, batch.root_scope_id)
    if not root:
        raise HTTPException(404, "未找到设计层级")
    ensure_scope_ready_for_implementation_preview(db, root)
    stored_instruction = str((batch.impact_analysis or {}).get("preview_instruction") or "")
    requested_instruction = payload.instruction.strip()
    # 仅当用户显式提供了与上次不同的修复意见时才全量清空重来；
    # 否则保留已生成的 runs 走断点续跑，只补齐缺失 / 过期层级。
    should_regenerate_all = (
        bool(requested_instruction) and requested_instruction != stored_instruction
    )
    if should_regenerate_all:
        clear_batch_preview_runs(db, batch)
        run_instruction = payload.instruction
        summary = "正在按修改意见重新生成递归实现计划"
    else:
        run_instruction = payload.instruction or stored_instruction
        summary = "正在继续生成递归实现计划（已完成的层级会被保留）"
    batch.status = "planning"
    batch.impact_analysis = {
        "summary": summary,
        "affected": [],
        "preview_instruction": run_instruction,
    }
    job = create_preview_job(db, batch, retry=True)
    db.commit()
    db.refresh(batch)
    db.refresh(job)
    asyncio.create_task(build_implementation_batch_preview(batch.id, run_instruction, job.id))
    await publish_job_update(job)
    return serialize_implementation_batch(db, batch)


@router.post(
    "/implementation-batches/{batch_id}/retry-tasks",
    response_model=ImplementationBatchRead,
)
async def retry_implementation_batch_tasks(
    batch_id: str,
    db: Session = Depends(get_db),
) -> ImplementationBatchRead:
    """重试批次中所有失败、中断或取消的实现任务。"""
    batch = db.get(ImplementationBatch, batch_id)
    if not batch:
        raise HTTPException(404, "未找到递归实现批次")
    runs = list(
        db.scalars(
            select(ImplementationRun).where(ImplementationRun.batch_id == batch.id)
        ).all()
    )
    retried = 0
    for run in runs:
        if run.status in {JobStatus.failed, JobStatus.interrupted, JobStatus.cancelled}:
            job = db.get(Job, run.job_id) if run.job_id else None
            if not job:
                continue
            scope = db.get(DesignScope, run.scope_id)
            if scope and scope.status == DesignStatus.implementing:
                scope.status = DesignStatus.approved
            reset_run_for_queue(run, job, "组件实现任务已重试排队")
            retried += 1
    if retried > 0:
        db.commit()
        batch.status = "queued"
        db.commit()
        for run in runs:
            if run.status == JobStatus.queued:
                launch(run.id)
    return serialize_implementation_batch(db, batch)


@router.get(
    "/implementation-batches/{batch_id}",
    response_model=ImplementationBatchRead,
)
def read_implementation_batch(
    batch_id: str,
    db: Session = Depends(get_db),
) -> ImplementationBatchRead:
    batch = db.get(ImplementationBatch, batch_id)
    if not batch:
        raise HTTPException(404, "未找到递归实现批次")
    return serialize_implementation_batch(db, batch)


@router.get(
    "/scopes/{scope_id}/implementation-batch",
    response_model=ImplementationBatchRead | None,
)
def latest_scope_implementation_batch(
    scope_id: str,
    db: Session = Depends(get_db),
) -> ImplementationBatchRead | None:
    if not db.get(DesignScope, scope_id):
        raise HTTPException(404, "未找到设计层级")
    batch = db.scalar(
        select(ImplementationBatch)
        .outerjoin(
            ImplementationRun,
            ImplementationRun.batch_id == ImplementationBatch.id,
        )
        .where(
            or_(
                ImplementationBatch.root_scope_id == scope_id,
                ImplementationRun.scope_id == scope_id,
            )
        )
        .order_by(ImplementationBatch.updated_at.desc())
    )
    return serialize_implementation_batch(db, batch) if batch else None


@router.post(
    "/implementation-batches/{batch_id}/scopes/{scope_id}/regenerate",
    response_model=ImplementationBatchRead,
)
async def regenerate_batch_scope(
    batch_id: str,
    scope_id: str,
    payload: ImplementationBatchRegenerateRequest,
    db: Session = Depends(get_db),
) -> ImplementationBatchRead:
    batch = db.get(ImplementationBatch, batch_id)
    scope = db.get(DesignScope, scope_id)
    if not batch or not scope:
        raise HTTPException(404, "未找到批次或设计层级")
    if batch.status != "draft":
        raise HTTPException(409, "只有暂存批次可以重新生成计划")
    run = db.scalar(
        select(ImplementationRun).where(
            ImplementationRun.batch_id == batch.id,
            ImplementationRun.scope_id == scope.id,
        )
    )
    if not run:
        raise HTTPException(404, "该层级不在当前实现批次中")
    project = db.get(Project, batch.project_id)
    regenerated = await preview_implementation(
        db,
        project,
        scope,
        payload.instruction,
        batch_id=batch.id,
    )
    if regenerated.id != run.id:
        raise HTTPException(409, "无法复用当前批次计划")
    return save_change_set_plan_revision(db, batch, payload.instruction)


@router.post(
    "/implementation-batches/{batch_id}/approve",
    response_model=ImplementationBatchRead,
)
async def approve_implementation_batch(
    batch_id: str,
    db: Session = Depends(get_db),
) -> ImplementationBatchRead:
    batch = db.get(ImplementationBatch, batch_id)
    if not batch:
        raise HTTPException(404, "未找到递归实现批次")
    if batch.status != "draft":
        raise HTTPException(409, "该批次已经提交")
    if batch.change_set_id:
        project = db.get(Project, batch.project_id)
        if not project or project.current_change_set_id != batch.change_set_id:
            raise HTTPException(409, "旧版本的实现计划不能提交执行")
    runs = list(
        db.scalars(select(ImplementationRun).where(ImplementationRun.batch_id == batch.id)).all()
    )
    blocked = unresolved_boundary_runs(runs)
    if blocked:
        raise HTTPException(
            409,
            "以下层级需要先处理边界方案：" + "、".join(run_scope_names(db, blocked)),
        )
    conflicts = batch_coordination_conflicts(db, batch)
    if conflicts:
        raise HTTPException(
            409,
            "递归实现计划存在公共契约或依赖顺序冲突，请先协调后再整批实施："
            + "、".join(conflicts),
        )
    if not runs:
        batch.status = "completed"
        db.commit()
        return serialize_implementation_batch(db, batch)
    queue_batch_runs(db, batch, runs)
    batch.status = "queued"
    db.commit()
    launch()
    await publish_workbench_update(batch.project_id)
    return serialize_implementation_batch(db, batch)


@router.post(
    "/implementation-batches/{batch_id}/scopes/{scope_id}/approve",
    response_model=ImplementationBatchRead,
)
async def approve_implementation_batch_scope(
    batch_id: str,
    scope_id: str,
    db: Session = Depends(get_db),
) -> ImplementationBatchRead:
    batch = db.get(ImplementationBatch, batch_id)
    if not batch:
        raise HTTPException(404, "未找到递归实现批次")
    if batch.status != "draft":
        raise HTTPException(409, "该批次已经提交")
    if batch.change_set_id:
        project = db.get(Project, batch.project_id)
        if not project or project.current_change_set_id != batch.change_set_id:
            raise HTTPException(409, "旧版本的实现计划不能提交执行")
    run = db.scalar(
        select(ImplementationRun).where(
            ImplementationRun.batch_id == batch.id,
            ImplementationRun.scope_id == scope_id,
        )
    )
    if not run:
        raise HTTPException(404, "该层级不在当前实现批次中")
    runs = collect_batch_dependency_closure(db, batch, run)
    blocked = unresolved_boundary_runs(runs)
    if blocked:
        raise HTTPException(
            409,
            "该层级或依赖子任务需要先处理边界方案：" + "、".join(run_scope_names(db, blocked)),
        )
    conflicts = batch_coordination_conflicts(db, batch)
    if conflicts:
        selected_file_paths = {
            str(item.get("path") or "")
            for item in runs
            for item in ImplementationPlan.model_validate(item.plan).files
        }
        selected_provider_ids = {
            provided.interface_id
            for item in runs
            for provided in ImplementationPlan.model_validate(item.plan).provides
        }
        affected = [
            conflict
            for conflict in conflicts
            if conflict in selected_file_paths
            or conflict.removeprefix("公共契约 ") in selected_provider_ids
            or conflict.startswith("公共契约依赖循环 ")
        ]
        if affected:
            raise HTTPException(
                409,
                "该层级或依赖子任务存在公共契约或依赖顺序冲突，请先协调："
                + "、".join(affected),
            )
    queue_batch_runs(db, batch, runs)
    if all_batch_runs_submitted(db, batch):
        batch.status = "queued"
    db.commit()
    launch()
    await publish_workbench_update(batch.project_id)
    return serialize_implementation_batch(db, batch)


@router.post("/implementations/{run_id}/retry", response_model=ImplementationRunRead)
async def retry_implementation(
    run_id: str,
    db: Session = Depends(get_db),
) -> ImplementationRun:
    run = db.get(ImplementationRun, run_id)
    if not run:
        raise HTTPException(404, "未找到实现任务")
    if run.status not in {JobStatus.failed, JobStatus.interrupted, JobStatus.cancelled}:
        raise HTTPException(409, "只有失败、中断或取消的实现任务可以重试")
    job = db.get(Job, run.job_id) if run.job_id else None
    scope = db.get(DesignScope, run.scope_id)
    if scope and scope.status == DesignStatus.implementing:
        scope.status = DesignStatus.approved
    reset_run_for_queue(run, job, "组件实现任务已手动重试排队")
    db.commit()
    if job:
        await event_bus.publish(
            {"type": "job.updated", "job": JobRead.model_validate(job).model_dump(mode="json")}
        )
    launch(run.id)
    return run


@router.post("/jobs/{job_id}/retry-implementation", response_model=ImplementationRunRead)
async def retry_implementation_job(
    job_id: str,
    db: Session = Depends(get_db),
) -> ImplementationRun:
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(404, "未找到任务")
    run = db.scalar(select(ImplementationRun).where(ImplementationRun.job_id == job.id))
    if not run:
        raise HTTPException(404, "未找到实现任务")
    if run.status not in {JobStatus.failed, JobStatus.interrupted, JobStatus.cancelled}:
        raise HTTPException(409, "只有失败、中断或取消的实现任务可以重试")
    scope = db.get(DesignScope, run.scope_id)
    if scope and scope.status == DesignStatus.implementing:
        scope.status = DesignStatus.approved
    reset_run_for_queue(run, job, "组件实现任务已手动重试排队")
    db.commit()
    await event_bus.publish(
        {"type": "job.updated", "job": JobRead.model_validate(job).model_dump(mode="json")}
    )
    launch(run.id)
    return run


def serialize_workbench_task(
    db: Session,
    run: ImplementationRun,
) -> ImplementationTaskRead:
    job = db.get(Job, run.job_id) if run.job_id else None
    if job and job.kind != "implementation":
        job = None
    commands = list(
        db.scalars(
            select(CommandRun)
            .where(CommandRun.implementation_id == run.id)
            .order_by(CommandRun.created_at)
        ).all()
    )
    repairs = list(
        db.scalars(
            select(ImplementationRepairRound)
            .where(ImplementationRepairRound.implementation_id == run.id)
            .order_by(ImplementationRepairRound.round_number)
        ).all()
    )
    approvals = list(
        db.scalars(
            select(ImplementationCommandApproval)
            .where(ImplementationCommandApproval.implementation_id == run.id)
            .order_by(ImplementationCommandApproval.created_at)
        ).all()
    )
    readiness = block_reason = next_action = None
    scope = db.get(DesignScope, run.scope_id)
    if scope:
        latest_expansion = latest_expansion_for_scope(db, scope)
        readiness, block_reason, next_action = compute_scope_task_readiness(
            scope, latest_expansion
        )
    return ImplementationTaskRead(
        run=ImplementationRunRead.model_validate(run),
        job=JobRead.model_validate(job) if job else None,
        commands=[
            {
                "id": item.id,
                "command": item.command,
                "exit_code": item.exit_code,
                "output": item.output,
                "created_at": item.created_at,
            }
            for item in commands
        ],
        repairs=repairs,
        approvals=approvals,
        readiness=readiness,
        block_reason=block_reason,
        next_action=next_action,
    )


@router.get(
    "/projects/{project_id}/implementation-workbench",
    response_model=list[ImplementationTaskRead],
)
def implementation_workbench(
    project_id: str,
    db: Session = Depends(get_db),
) -> list[ImplementationTaskRead]:
    if not db.get(Project, project_id):
        raise HTTPException(404, "未找到项目")
    runs = list(
        db.scalars(
            select(ImplementationRun)
            .where(
                ImplementationRun.project_id == project_id,
                ImplementationRun.job_id.is_not(None),
            )
            .order_by(ImplementationRun.created_at.desc())
            .limit(100)
        ).all()
    )
    return [serialize_workbench_task(db, run) for run in runs]


async def publish_workbench_update(project_id: str) -> None:
    await event_bus.publish({"type": "implementation.workbench.updated", "project_id": project_id})


@router.patch(
    "/implementations/{run_id}/auto-command-review",
    response_model=ImplementationTaskRead,
)
async def update_auto_command_review(
    run_id: str,
    payload: ImplementationAutoReviewUpdate,
    db: Session = Depends(get_db),
) -> ImplementationTaskRead:
    run = db.get(ImplementationRun, run_id)
    if not run:
        raise HTTPException(404, "未找到实现任务")
    run.auto_command_review = payload.enabled
    project = db.get(Project, run.project_id)
    job = db.get(Job, run.job_id) if run.job_id else None
    if payload.enabled and project:
        await auto_review_pending_commands(db, project, run)
        if run.stage == "waiting_approval":
            queue_after_approval_decision(
                db,
                run,
                job,
                "待审批命令已通过自动审核，任务重新排队",
            )
    db.commit()
    if run.status == JobStatus.queued:
        launch(run.id)
    if job:
        await event_bus.publish(
            {
                "type": "job.updated",
                "job": JobRead.model_validate(job).model_dump(mode="json"),
            }
        )
    await publish_workbench_update(run.project_id)
    return serialize_workbench_task(db, run)


def queue_after_approval_decision(
    db: Session,
    run: ImplementationRun,
    job: Job | None,
    message: str,
) -> None:
    remaining = db.scalar(
        select(ImplementationCommandApproval.id).where(
            ImplementationCommandApproval.implementation_id == run.id,
            ImplementationCommandApproval.status == "pending",
        )
    )
    if remaining:
        return
    run.status = JobStatus.queued
    run.stage = "queued"
    if job:
        job.status = JobStatus.queued
        job.progress = 0
        job.error = None
        job.message = message
        job.result = {"run_id": run.id, "scope_id": run.scope_id}


def update_repair_round_decision(
    db: Session,
    approval: ImplementationCommandApproval,
) -> None:
    if not approval.repair_round_id:
        return
    statuses = list(
        db.scalars(
            select(ImplementationCommandApproval.status).where(
                ImplementationCommandApproval.repair_round_id == approval.repair_round_id
            )
        ).all()
    )
    if "pending" in statuses:
        return
    repair = db.get(ImplementationRepairRound, approval.repair_round_id)
    if repair:
        repair.status = "rejected" if "rejected" in statuses else "approved"


@router.post(
    "/implementation-command-approvals/{approval_id}/approve",
    response_model=ImplementationTaskRead,
)
async def approve_implementation_command(
    approval_id: str,
    db: Session = Depends(get_db),
) -> ImplementationTaskRead:
    approval = db.get(ImplementationCommandApproval, approval_id)
    if not approval:
        raise HTTPException(404, "未找到命令审批")
    if approval.status != "pending":
        raise HTTPException(409, "该命令审批已经处理")
    run = db.get(ImplementationRun, approval.implementation_id)
    if not run:
        raise HTTPException(404, "未找到实现任务")
    if approval.command_hash != command_hash(approval.command):
        raise HTTPException(409, "命令内容已变化，需要重新生成审批")
    approval.status = "approved"
    db.flush()
    update_repair_round_decision(db, approval)
    job = db.get(Job, run.job_id) if run.job_id else None
    queue_after_approval_decision(db, run, job, "高风险命令已批准，任务重新排队")
    db.commit()
    if job and run.status == JobStatus.queued:
        await event_bus.publish(
            {"type": "job.updated", "job": JobRead.model_validate(job).model_dump(mode="json")}
        )
        launch(run.id)
    await publish_workbench_update(run.project_id)
    return serialize_workbench_task(db, run)


@router.post(
    "/implementation-command-approvals/{approval_id}/reject",
    response_model=ImplementationTaskRead,
)
async def reject_implementation_command(
    approval_id: str,
    db: Session = Depends(get_db),
) -> ImplementationTaskRead:
    approval = db.get(ImplementationCommandApproval, approval_id)
    if not approval:
        raise HTTPException(404, "未找到命令审批")
    if approval.status != "pending":
        raise HTTPException(409, "该命令审批已经处理")
    run = db.get(ImplementationRun, approval.implementation_id)
    if not run:
        raise HTTPException(404, "未找到实现任务")
    approval.status = "rejected"
    db.flush()
    update_repair_round_decision(db, approval)
    job = db.get(Job, run.job_id) if run.job_id else None
    queue_after_approval_decision(db, run, job, "命令已拒绝，正在寻找安全替代方案")
    db.commit()
    if job and run.status == JobStatus.queued:
        await event_bus.publish(
            {"type": "job.updated", "job": JobRead.model_validate(job).model_dump(mode="json")}
        )
        launch(run.id)
    await publish_workbench_update(run.project_id)
    return serialize_workbench_task(db, run)


@router.post(
    "/implementation-command-approvals/{approval_id}/revise",
    response_model=ImplementationTaskRead,
)
async def revise_implementation_command(
    approval_id: str,
    payload: ImplementationCommandRevisionRequest,
    db: Session = Depends(get_db),
) -> ImplementationTaskRead:
    approval = db.get(ImplementationCommandApproval, approval_id)
    if not approval:
        raise HTTPException(404, "未找到命令审批")
    if approval.status != "pending":
        raise HTTPException(409, "该命令审批已经处理")
    run = db.get(ImplementationRun, approval.implementation_id)
    if not run:
        raise HTTPException(404, "未找到实现任务")
    project = db.get(Project, run.project_id)
    if not project:
        raise HTTPException(404, "未找到项目")

    errors: list[str] = []
    revised = None
    decision = None
    for _ in range(3):
        suggestion = payload.suggestion
        if errors:
            suggestion += "\n上一版命令不可接受，请根据以下错误继续降低风险：" + "；".join(errors)
        revised = await generate_revised_command(
            db,
            run,
            approval,
            suggestion,
        )
        decisions = await assess_command_risks(db, project, [revised.command])
        decision = decisions[0]
        if decision.risk != "forbidden":
            break
        errors.append(decision.reason)
    else:
        raise HTTPException(409, f"无法生成可执行的新命令：{'；'.join(errors)}")

    approval.status = "superseded"
    approval.execution_output = f"用户建议：{payload.suggestion}"
    round_number = (
        db.scalar(
            select(func.max(ImplementationRepairRound.round_number)).where(
                ImplementationRepairRound.implementation_id == run.id
            )
        )
        or 0
    ) + 1
    repair = ImplementationRepairRound(
        implementation_id=run.id,
        round_number=round_number,
        diagnosis=f"根据用户建议改写命令：{payload.suggestion}",
        plan={
            "diagnosis": f"根据用户建议改写命令：{payload.suggestion}",
            "files": [],
            "commands": [revised.model_dump()],
        },
        failure=dict(run.last_failure or {}),
        status="generated",
    )
    db.add(repair)
    db.flush()
    run.repair_attempts += 1
    cumulative = list(run.cumulative_repairs or [])
    cumulative.append(repair.plan)
    run.cumulative_repairs = cumulative

    if decision.risk == "approval_required":
        repair.status = "waiting_approval"
        db.add(
            ImplementationCommandApproval(
                implementation_id=run.id,
                repair_round_id=repair.id,
                command=revised.command,
                command_hash=command_hash(revised.command),
                reason=revised.reason or decision.reason,
                impact=revised.impact or decision.impact or decision.reason,
                risk="approval_required",
                status="pending",
            )
        )
    else:
        repair.status = "applied"

    job = db.get(Job, run.job_id) if run.job_id else None
    db.flush()
    if decision.risk == "approval_required":
        await auto_review_pending_commands(db, project, run)
    still_pending = bool(
        db.scalar(
            select(ImplementationCommandApproval.id).where(
                ImplementationCommandApproval.implementation_id == run.id,
                ImplementationCommandApproval.status == "pending",
            )
        )
    )
    queue_after_approval_decision(
        db,
        run,
        job,
        (
            "用户建议已生成安全命令，任务重新排队"
            if not still_pending
            else "用户建议已生成新命令，请继续审批"
        ),
    )
    if still_pending:
        run.status = JobStatus.interrupted
        run.stage = "waiting_approval"
        if job:
            job.status = JobStatus.interrupted
            job.progress = 55
            job.message = "用户建议已生成新的待审批命令"
    db.commit()
    if job:
        await event_bus.publish(
            {
                "type": "job.updated",
                "job": JobRead.model_validate(job).model_dump(mode="json"),
            }
        )
    if run.status == JobStatus.queued:
        launch(run.id)
    await publish_workbench_update(run.project_id)
    return serialize_workbench_task(db, run)


@router.post(
    "/implementations/{run_id}/select-repair-solution",
    response_model=ActionRequestRead,
    status_code=status.HTTP_202_ACCEPTED,
)
async def select_repair_solution(
    run_id: str,
    payload: ImplementationSolutionSelection,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
) -> ActionRequest:
    run = db.get(ImplementationRun, run_id)
    if not run:
        raise HTTPException(404, "未找到实现任务")
    active = db.scalar(
        select(ActionRequest)
        .where(
            ActionRequest.action_type == "implementation_solution",
            ActionRequest.target_id == run.id,
            ActionRequest.status.in_(["queued", "running"]),
        )
        .order_by(ActionRequest.created_at.desc())
    )
    if active:
        return active
    if run.stage != "waiting_solution":
        raise HTTPException(409, "该实现任务当前不需要选择修复方案")
    request_payload = payload.model_dump(exclude_none=True)
    action, created = create_action_request(
        db,
        project_id=run.project_id,
        action_type="implementation_solution",
        target_type="implementation",
        target_id=run.id,
        idempotency_key=idempotency_key or str(uuid4()),
        payload=request_payload,
        job_id=run.job_id,
        message="修复方案已受理，正在后台生成计划",
    )
    if created:
        run.status = JobStatus.interrupted
        run.stage = "solution_planning"
        job = db.get(Job, run.job_id) if run.job_id else None
        if job:
            job.status = JobStatus.interrupted
            job.progress = 60
            job.error = None
            job.message = "正在根据用户选择生成修复计划"
        db.commit()
        await publish_action_request(action)
        await publish_workbench_update(run.project_id)
        launch_action_request(action.id)
    return action


async def apply_repair_solution(
    run_id: str,
    payload: ImplementationSolutionSelection,
    db: Session,
) -> ImplementationTaskRead:
    run = db.get(ImplementationRun, run_id)
    if not run:
        raise HTTPException(404, "未找到实现任务")
    if run.stage not in {"waiting_solution", "solution_planning"}:
        raise HTTPException(409, "该实现任务当前不需要选择修复方案")
    project = db.get(Project, run.project_id)
    if not project:
        raise HTTPException(404, "未找到项目")
    options = list(run.solution_options or [])
    if payload.option_id:
        option = next(
            (item for item in options if item.get("id") == payload.option_id),
            None,
        )
        if not option:
            raise HTTPException(404, "未找到所选修复方案")
        solution = {"source": "model_option", **option}
    else:
        solution = {
            "source": "custom",
            "title": "用户自定义方案",
            "description": payload.custom_solution,
            "action": (
                str(
                    (run.last_failure or {}).get(
                        "recommended_escalation",
                        "upgrade_project",
                    )
                )
                if (run.last_failure or {}).get("exception_type") == "TaskBoundaryViolation"
                else "directed_repair"
            ),
            "instruction": payload.custom_solution,
        }
    action = str(solution.get("action") or "directed_repair")
    if action == "retry_scoped":
        scope = db.get(DesignScope, run.scope_id)
        if not scope:
            raise HTTPException(404, "未找到设计层级")
        try:
            plan, contract_fingerprint, planned_commit_sha = await generate_implementation_plan(
                db,
                project,
                scope,
                str(solution.get("instruction") or solution["description"]),
            )
        except Exception as exc:
            raise HTTPException(409, f"无法在当前组件边界内重新生成计划：{exc}") from exc
        run.plan = plan.model_dump()
        run.contract_fingerprint = contract_fingerprint
        run.planned_commit_sha = planned_commit_sha
        run.plan_fingerprint = plan_fingerprint(run.plan)
        run.selected_solution = solution
        run.solution_options = []
        run.last_failure = None
        run.status = JobStatus.queued
        run.stage = "queued"
        job = db.get(Job, run.job_id) if run.job_id else None
        if job:
            job.status = JobStatus.queued
            job.progress = 0
            job.error = None
            job.message = "已按当前组件边界重新生成计划并排队"
            job.result = {"run_id": run.id, "scope_id": run.scope_id}
        db.commit()
        if job:
            await event_bus.publish(
                {
                    "type": "job.updated",
                    "job": JobRead.model_validate(job).model_dump(mode="json"),
                }
            )
        if job:
            launch(run.id)
        await publish_workbench_update(run.project_id)
        return serialize_workbench_task(db, run)
    if action in {"upgrade_project", "upgrade_contract", "provision_environment"}:
        if action == "upgrade_contract":
            action_type = "contract_repair"
        elif action == "provision_environment":
            action_type = "environment_provisioning"
        else:
            action_type = "custom"
        instruction = str(solution.get("instruction") or solution.get("description") or "")
        instruction = (
            f"原组件任务：{run.summary}\n"
            f"原边界错误：{json.dumps(run.last_failure or {}, ensure_ascii=False)}\n"
            f"升级要求：{instruction}\n"
            "必须解决原任务目标，完成跨模块一致性修复和项目级完整验证。"
        )
        # 先创建 ProjectActionRun 和 Job 并发布事件，让前端立即显示任务队列条目，
        # 然后再异步生成计划，避免用户看到长时间的空白等待。
        if action == "provision_environment":
            queued_message = "全局环境准备任务已排队"
        elif action == "upgrade_contract":
            queued_message = "项目契约修复任务已排队"
        else:
            queued_message = "跨模块项目任务已排队"
        project_job = Job(
            project_id=project.id,
            kind="project_action",
            status=JobStatus.queued,
            progress=0,
            message=queued_message,
        )
        db.add(project_job)
        db.flush()
        placeholder_plan = ProjectActionPlan(
            title=f"{run.summary} 升级任务",
            summary="正在生成升级计划，请稍候...",
            files=[],
            validation=ValidationSpec(mode="project_maintenance"),
            impact_analysis={"summary": "正在分析影响范围..."},
        ).model_dump()
        project_action = ProjectActionRun(
            project_id=project.id,
            job_id=project_job.id,
            action_type=action_type,
            instruction=instruction,
            status=JobStatus.queued,
            stage="queued",
            plan=placeholder_plan,
            source_fingerprint=source_fingerprint(project),
            impact_analysis={"summary": "正在分析影响范围..."},
            auto_command_review=(
                command_auto_review_default(db)
                if action == "provision_environment"
                else run.auto_command_review
            ),
        )
        db.add(project_action)
        db.flush()
        project_job.result = {
            "project_action_id": project_action.id,
            "upgraded_from_implementation_id": run.id,
        }
        run.selected_solution = {
            **solution,
            "project_action_id": project_action.id,
        }
        run.solution_options = []
        run.status = JobStatus.interrupted
        run.stage = "waiting_project_action"
        scope = db.get(DesignScope, run.scope_id)
        if scope:
            scope.status = DesignStatus.approved
            scope.implementation_status = "changes_pending"
        job = db.get(Job, run.job_id) if run.job_id else None
        if job:
            job.status = JobStatus.interrupted
            job.error = None
            if action == "upgrade_contract":
                job.message = "组件任务已升级为项目契约任务"
            elif action == "provision_environment":
                job.message = "组件任务已交由全局环境准备任务处理"
            else:
                job.message = "组件任务已升级为项目级任务"
            job.result = {
                "run_id": run.id,
                "scope_id": run.scope_id,
                "project_action_id": project_action.id,
                "preflight": "task_upgraded",
            }
        if job:
            refresh_batch_status(db, run)
        refresh_dependent_jobs(db, run)
        db.commit()
        if job:
            await event_bus.publish(
                {
                    "type": "job.updated",
                    "job": JobRead.model_validate(job).model_dump(mode="json"),
                }
            )
        await event_bus.publish(
            {
                "type": "job.updated",
                "job": JobRead.model_validate(project_job).model_dump(mode="json"),
            }
        )
        await publish_workbench_update(run.project_id)

        # 后台生成真实计划并更新
        try:
            project_plan = await generate_project_action_plan(
                db,
                project,
                action_type,
                instruction,
            )
            project_action.plan = project_plan.model_dump()
            project_action.impact_analysis = project_plan.impact_analysis
            if action == "upgrade_contract":
                project_job.message = "项目契约修复任务已生成计划"
            elif action == "provision_environment":
                project_job.message = "全局环境准备任务已生成计划"
            else:
                project_job.message = "跨模块项目任务已生成计划"
            project_job.progress = 10
            db.commit()
            await event_bus.publish(
                {
                    "type": "job.updated",
                    "job": JobRead.model_validate(project_job).model_dump(mode="json"),
                }
            )
        except Exception as exc:
            project_action.status = JobStatus.failed
            project_action.stage = "failed"
            project_job.status = JobStatus.failed
            project_job.error = f"升级计划生成失败：{exc}"
            project_job.message = "升级计划生成失败"
            db.commit()
            await event_bus.publish(
                {
                    "type": "job.updated",
                    "job": JobRead.model_validate(project_job).model_dump(mode="json"),
                }
            )
            await publish_workbench_update(run.project_id)
            return serialize_workbench_task(db, run)

        launch_project_action(project_action.id)
        await publish_workbench_update(run.project_id)
        return serialize_workbench_task(db, run)
    try:
        errors: list[str] = []
        decisions = []
        for _ in range(3):
            directed_solution = dict(solution)
            if errors:
                directed_solution["previous_plan_errors"] = errors
                directed_solution["instruction"] = (
                    "上一份计划无法安全执行，请改用独立命令或纯文件修改。"
                )
            repair = await generate_directed_repair_plan(
                db,
                project,
                run,
                directed_solution,
            )
            try:
                validate_repair_plan(repair)
                decisions = await assess_command_risks(
                    db,
                    project,
                    [item.command for item in repair.commands],
                )
                forbidden = [item for item in decisions if item.risk == "forbidden"]
                if forbidden:
                    raise ValueError(
                        "；".join(f"{item.command}：{item.reason}" for item in forbidden)
                    )
                break
            except ValueError as exc:
                errors.append(str(exc))
        else:
            raise ValueError("；".join(errors))
    except Exception as exc:
        detail = str(exc) or repr(exc) or type(exc).__name__
        raise HTTPException(409, f"无法生成所选方案的修复计划：{detail}") from exc
    run.selected_solution = solution
    _, requires_approval = create_repair_round(
        db,
        run,
        repair,
        dict(run.last_failure or {}),
        decisions,
    )
    if requires_approval:
        await auto_review_pending_commands(db, project, run)
        requires_approval = bool(
            db.scalar(
                select(ImplementationCommandApproval.id).where(
                    ImplementationCommandApproval.implementation_id == run.id,
                    ImplementationCommandApproval.status == "pending",
                )
            )
        )
    job = db.get(Job, run.job_id) if run.job_id else None
    if requires_approval:
        run.status = JobStatus.interrupted
        run.stage = "waiting_approval"
        if job:
            job.status = JobStatus.interrupted
            job.progress = 55
            job.error = None
            job.message = "用户方案包含高风险命令，请逐条批准"
            job.result = {
                "run_id": run.id,
                "scope_id": run.scope_id,
                "preflight": "command_approval_required",
            }
    else:
        run.status = JobStatus.queued
        run.stage = "queued"
        if job:
            job.status = JobStatus.queued
            job.progress = 0
            job.error = None
            job.message = "用户选择的修复方案已生成，任务重新排队"
            job.result = {"run_id": run.id, "scope_id": run.scope_id}
    db.commit()
    if job:
        await event_bus.publish(
            {
                "type": "job.updated",
                "job": JobRead.model_validate(job).model_dump(mode="json"),
            }
        )
    if run.status == JobStatus.queued:
        launch(run.id)
    await publish_workbench_update(run.project_id)
    return serialize_workbench_task(db, run)


@router.get("/implementations/queue", response_model=list[ImplementationRunRead])
def list_implementation_queue(
    project_id: str | None = None,
    db: Session = Depends(get_db),
) -> list[ImplementationRun]:
    statement = (
        select(ImplementationRun)
        .where(
            ImplementationRun.job_id.is_not(None),
            ImplementationRun.status.in_(
                [
                    JobStatus.queued,
                    JobStatus.running,
                    JobStatus.failed,
                    JobStatus.interrupted,
                ]
            ),
        )
        .order_by(
            (ImplementationRun.status == JobStatus.running).desc(),
            ImplementationRun.priority.desc(),
            ImplementationRun.created_at.asc(),
        )
    )
    if project_id:
        statement = statement.where(ImplementationRun.project_id == project_id)
    return list(db.scalars(statement).all())


@router.patch("/implementations/{run_id}/queue", response_model=ImplementationRunRead)
async def update_queue_item(
    run_id: str,
    payload: ImplementationQueueUpdate,
    db: Session = Depends(get_db),
) -> ImplementationRun:
    run = db.get(ImplementationRun, run_id)
    if not run:
        raise HTTPException(404, "未找到实现任务")
    if run.status not in {JobStatus.queued, JobStatus.failed, JobStatus.interrupted}:
        raise HTTPException(409, "只有排队、失败或中断的任务可以调整队列配置")
    if payload.priority is not None:
        run.priority = payload.priority
    if payload.max_attempts is not None:
        run.max_attempts = payload.max_attempts
    db.commit()
    db.refresh(run)
    launch(run.id)
    return run


@router.post("/implementations/{run_id}/complete", response_model=ImplementationRunRead)
async def complete_implementation_manually(
    run_id: str,
    db: Session = Depends(get_db),
) -> ImplementationRun:
    run = db.get(ImplementationRun, run_id)
    if not run:
        raise HTTPException(404, "未找到实现任务")
    if run.status not in {
        JobStatus.queued,
        JobStatus.running,
        JobStatus.failed,
        JobStatus.interrupted,
    }:
        raise HTTPException(409, "该实现任务当前无法手动完成")
    job = db.get(Job, run.job_id) if run.job_id else None
    scope = db.get(DesignScope, run.scope_id)
    active_task = running_tasks.get(run.id)
    if active_task:
        active_task.cancel()
    run.status = JobStatus.completed
    run.stage = "completed"
    if scope:
        scope.status = DesignStatus.implemented
        scope.implementation_status = "up_to_date"
        scope.implemented_revision = run.design_revision
    if job:
        result = job.result if isinstance(job.result, dict) else {}
        job.status = JobStatus.completed
        job.progress = 100
        job.error = None
        job.message = "用户已手动完成实现任务"
        job.result = result | {
            "run_id": run.id,
            "scope_id": run.scope_id,
            "manual_completion": True,
        }
    refresh_batch_status(db, run)
    refresh_dependent_jobs(db, run)
    db.commit()
    db.refresh(run)
    if job:
        await event_bus.publish(
            {"type": "job.updated", "job": JobRead.model_validate(job).model_dump(mode="json")}
        )
    return run


@router.get("/implementations/{run_id}", response_model=ImplementationRunRead)
def read_implementation(
    run_id: str,
    db: Session = Depends(get_db),
) -> ImplementationRun:
    run = db.get(ImplementationRun, run_id)
    if not run:
        raise HTTPException(404, "未找到实现任务")
    return run


@router.get("/jobs", response_model=list[JobRead])
def list_jobs(
    project_id: str | None = None,
    db: Session = Depends(get_db),
) -> list[Job]:
    statement = select(Job).order_by(Job.created_at.desc()).limit(100)
    if project_id:
        statement = statement.where(Job.project_id == project_id)
    return list(db.scalars(statement).all())


@router.post("/jobs/log", response_model=JobRead)
async def create_operation_log(
    payload: OperationLogWrite,
    db: Session = Depends(get_db),
) -> Job:
    if payload.project_id and not db.get(Project, payload.project_id):
        raise HTTPException(404, "未找到项目")
    job = Job(
        project_id=payload.project_id,
        kind=payload.kind,
        status=payload.status,
        progress=100 if payload.status == JobStatus.completed else 0,
        message=payload.message,
        error=payload.error,
        result=payload.result,
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    serialized = JobRead.model_validate(job).model_dump(mode="json")
    await event_bus.publish({"type": "job.updated", "job": serialized})
    return job


@router.post("/jobs/{job_id}/cancel", response_model=JobRead)
def cancel_job(job_id: str, db: Session = Depends(get_db)) -> Job:
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(404, "未找到任务")
    if job.status not in {JobStatus.queued, JobStatus.running}:
        raise HTTPException(409, "该任务当前无法取消")
    for run_id, task in tuple(running_tasks.items()):
        run = db.get(ImplementationRun, run_id)
        if run and run.job_id == job.id:
            task.cancel()
            run.status = JobStatus.cancelled
            run.stage = "failed"
            scope = db.get(DesignScope, run.scope_id)
            if scope:
                scope.status = DesignStatus.approved
                scope.implementation_status = "failed"
            refresh_batch_status(db, run)
            refresh_dependent_jobs(db, run)
    queued_run = db.scalar(select(ImplementationRun).where(ImplementationRun.job_id == job.id))
    if queued_run and queued_run.status == JobStatus.queued:
        queued_run.status = JobStatus.cancelled
        queued_run.stage = "failed"
        scope = db.get(DesignScope, queued_run.scope_id)
        if scope:
            scope.status = DesignStatus.approved
            scope.implementation_status = "failed"
        refresh_batch_status(db, queued_run)
        refresh_dependent_jobs(db, queued_run)
    # 也处理 ProjectActionRun
    queued_action = db.scalar(select(ProjectActionRun).where(ProjectActionRun.job_id == job.id))
    if queued_action and queued_action.status == JobStatus.queued:
        queued_action.status = JobStatus.cancelled
        queued_action.stage = "failed"
    job.status = JobStatus.cancelled
    job.message = "用户已取消任务"
    db.commit()
    return job


@router.post("/jobs/{job_id}/dismiss", response_model=JobRead)
def dismiss_preview_job(job_id: str, db: Session = Depends(get_db)) -> Job:
    """将预览任务从队列中移除。"""
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(404, "未找到任务")
    if job.status not in {
        JobStatus.queued,
        JobStatus.running,
        JobStatus.failed,
        JobStatus.interrupted,
        JobStatus.cancelled,
    }:
        raise HTTPException(409, "只有未完成的任务可以移除")
    job.status = JobStatus.cancelled
    job.message = "预览任务已从队列移除"
    db.commit()
    return job


@router.post("/dismiss/{run_id}", response_model=JobRead)
def dismiss_failed_run(run_id: str, db: Session = Depends(get_db)) -> Job:
    """将失败的任务标记为完成，从队列中移除。"""
    run = db.get(ImplementationRun, run_id)
    if not run:
        raise HTTPException(404, "未找到实现任务")
    if run.status not in {JobStatus.failed, JobStatus.interrupted, JobStatus.cancelled}:
        raise HTTPException(409, "只有失败、中断或取消的任务可以移除")
    run.status = JobStatus.completed
    run.stage = "completed"
    refresh_dependent_jobs(db, run)
    if run.batch_id:
        refresh_batch_status(db, run)
    db.commit()
    job = db.get(Job, run.job_id) if run.job_id else None
    return job or Job()
