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
)
from app.services.action_requests import (
    create_action_request,
    launch_action_request,
    publish_action_request,
)
from app.services.change_sets import ensure_baseline_change_set
from app.services.implementation import (
    analyze_implementation_impact,
    assess_command_risks,
    auto_review_pending_commands,
    command_hash,
    create_repair_round,
    execute_implementation,
    generate_directed_repair_plan,
    generate_implementation_plan,
    generate_revised_command,
    plan_fingerprint,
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
            break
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
            if statuses and all(status == JobStatus.completed for status in statuses):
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
    project = db.get(Project, root.project_id)
    if not project:
        raise HTTPException(404, "未找到项目")
    scopes = collect_scope_subtree(db, root)
    invalid = [
        scope.name
        for scope in scopes
        if scope.status not in {DesignStatus.approved, DesignStatus.implemented}
    ]
    if invalid:
        raise HTTPException(409, f"以下设计尚未确认：{'、'.join(invalid)}")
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
    batch = ImplementationBatch(
        project_id=project.id,
        root_scope_id=root.id,
        change_set_id=project.current_change_set_id,
        status="draft",
        design_snapshot={
            "scopes": [
                {
                    "scope_id": scope.id,
                    "parent_scope_id": scope.parent_scope_id,
                    "name": scope.name,
                    "revision": scope.revision,
                }
                for scope in scopes
            ]
        },
        impact_analysis=analysis.model_dump(),
        contract_fingerprint=contract.fingerprint,
    )
    db.add(batch)
    db.flush()
    runs_by_scope: dict[str, ImplementationRun] = {}
    reasons = {item.scope_id: item.reason for item in analysis.affected}
    for scope in sorted(scopes, key=lambda item: item.depth, reverse=True):
        if scope.id not in affected_ids:
            continue
        run = await preview_implementation(
            db,
            project,
            scope,
            "\n".join(
                part
                for part in [
                    payload.instruction.strip(),
                    f"影响分析：{reasons.get(scope.id, '')}",
                ]
                if part
            ),
            batch_id=batch.id,
            force_new=True,
        )
        runs_by_scope[scope.id] = run
    for scope_id_value, run in runs_by_scope.items():
        for child in scopes:
            if child.parent_scope_id == scope_id_value and child.id in runs_by_scope:
                db.add(
                    ImplementationDependency(
                        batch_id=batch.id,
                        implementation_id=run.id,
                        depends_on_id=runs_by_scope[child.id].id,
                    )
                )
    file_owners: dict[str, str] = {}
    collisions: list[str] = []
    providers: dict[str, str] = {}
    plans: dict[str, ImplementationPlan] = {}
    for scope_id_value, run in runs_by_scope.items():
        plan = ImplementationPlan.model_validate(run.plan)
        plans[scope_id_value] = plan
        for item in plan.files:
            path = str(item.get("path") or "")
            previous = file_owners.get(path)
            if previous and previous != scope_id_value:
                collisions.append(path)
            file_owners[path] = scope_id_value
        for provided in plan.provides:
            if provided in providers and providers[provided] != scope_id_value:
                collisions.append(f"公共契约 {provided}")
            providers[provided] = scope_id_value
    if collisions:
        for run in runs_by_scope.values():
            db.delete(run)
        db.delete(batch)
        db.commit()
        raise HTTPException(
            409,
            "递归实现计划存在跨任务写入或公共契约冲突，"
            "请先创建项目级契约任务统一处理：" + "、".join(sorted(set(collisions))),
        )
    existing_dependencies = {
        (item.implementation_id, item.depends_on_id)
        for item in db.scalars(
            select(ImplementationDependency).where(ImplementationDependency.batch_id == batch.id)
        ).all()
    }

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

    dependency_conflicts: list[str] = []
    for consumer_scope_id, plan in plans.items():
        consumer = runs_by_scope[consumer_scope_id]
        for required in plan.requires:
            provider_scope_id = providers.get(required)
            if not provider_scope_id or provider_scope_id == consumer_scope_id:
                continue
            provider = runs_by_scope[provider_scope_id]
            pair = (consumer.id, provider.id)
            if pair not in existing_dependencies:
                if dependency_reaches(provider.id, consumer.id):
                    dependency_conflicts.append(required)
                    continue
                db.add(
                    ImplementationDependency(
                        batch_id=batch.id,
                        implementation_id=consumer.id,
                        depends_on_id=provider.id,
                    )
                )
                existing_dependencies.add(pair)
    if dependency_conflicts:
        for run in runs_by_scope.values():
            db.delete(run)
        db.delete(batch)
        db.commit()
        raise HTTPException(
            409,
            "公共契约依赖与设计树执行顺序形成循环，"
            "请将这些契约提升为项目级任务先行实现：" + "、".join(sorted(set(dependency_conflicts))),
        )
    if not runs_by_scope:
        batch.status = "completed"
    db.commit()
    db.refresh(batch)
    return save_change_set_plan_revision(db, batch, payload.instruction)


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
    if not runs:
        batch.status = "completed"
        db.commit()
        return serialize_implementation_batch(db, batch)
    for run in runs:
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
    if run.status not in {JobStatus.failed, JobStatus.interrupted}:
        raise HTTPException(409, "只有失败或中断的实现任务可以重试")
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
    if run.status not in {JobStatus.failed, JobStatus.interrupted}:
        raise HTTPException(409, "只有失败或中断的实现任务可以重试")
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
            .order_by(ImplementationRun.updated_at.desc())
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
        launch(run.id)
        await publish_workbench_update(run.project_id)
        return serialize_workbench_task(db, run)
    if action in {"upgrade_project", "upgrade_contract"}:
        action_type = "contract_repair" if action == "upgrade_contract" else "custom"
        instruction = str(solution.get("instruction") or solution.get("description") or "")
        instruction = (
            f"原组件任务：{run.summary}\n"
            f"原边界错误：{json.dumps(run.last_failure or {}, ensure_ascii=False)}\n"
            f"升级要求：{instruction}\n"
            "必须解决原任务目标，完成跨模块一致性修复和项目级完整验证。"
        )
        try:
            project_plan = await generate_project_action_plan(
                db,
                project,
                action_type,
                instruction,
            )
        except Exception as exc:
            raise HTTPException(409, f"无法生成升级后的项目任务：{exc}") from exc
        project_job = Job(
            project_id=project.id,
            kind="project_action",
            status=JobStatus.queued,
            progress=0,
            message=(
                "项目契约修复任务已排队" if action == "upgrade_contract" else "跨模块项目任务已排队"
            ),
        )
        db.add(project_job)
        db.flush()
        project_action = ProjectActionRun(
            project_id=project.id,
            job_id=project_job.id,
            action_type=action_type,
            instruction=instruction,
            status=JobStatus.queued,
            stage="queued",
            plan=project_plan.model_dump(),
            source_fingerprint=source_fingerprint(project),
            impact_analysis=project_plan.impact_analysis,
            auto_command_review=run.auto_command_review,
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
            job.message = (
                "组件任务已升级为项目契约任务"
                if action == "upgrade_contract"
                else "组件任务已升级为项目级任务"
            )
            job.result = {
                "run_id": run.id,
                "scope_id": run.scope_id,
                "project_action_id": project_action.id,
                "preflight": "task_upgraded",
            }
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
        raise HTTPException(409, f"无法生成所选方案的修复计划：{exc}") from exc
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
    job.status = JobStatus.cancelled
    job.message = "用户已取消任务"
    db.commit()
    return job
