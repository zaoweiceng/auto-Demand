import asyncio

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import SessionLocal, get_db
from app.events import event_bus
from app.models import (
    DesignScope,
    DesignStatus,
    ImplementationRun,
    Job,
    JobStatus,
    Project,
)
from app.schemas import (
    ImplementationApproveRequest,
    ImplementationPlan,
    ImplementationPreviewRequest,
    ImplementationQueueUpdate,
    ImplementationRunRead,
    JobRead,
    OperationLogWrite,
)
from app.services.implementation import execute_implementation, preview_implementation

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
        run = db.scalar(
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
        )
        if not run:
            return None
        run.attempts += 1
        job = db.get(Job, run.job_id) if run.job_id else None
        if job:
            job.message = (
                f"组件实现任务准备执行（第 {run.attempts}/{run.max_attempts} 次）"
            )
        db.commit()
        return run.id


def should_auto_retry(run_id: str) -> bool:
    with SessionLocal() as db:
        run = db.get(ImplementationRun, run_id)
        if not run or run.status != JobStatus.failed:
            return False
        job = db.get(Job, run.job_id) if run.job_id else None
        result = job.result if job and isinstance(job.result, dict) else {}
        if result.get("preflight") == "dirty_worktree":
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
    run.attempts = 0
    if job:
        result = job.result if isinstance(job.result, dict) else {}
        job.status = JobStatus.queued
        job.progress = 0
        job.error = None
        job.message = message
        job.result = result | {"run_id": run.id, "scope_id": run.scope_id}


@router.post("/implementations/preview", response_model=ImplementationRunRead)
async def preview(
    payload: ImplementationPreviewRequest,
    db: Session = Depends(get_db),
) -> ImplementationRun:
    scope = db.get(DesignScope, payload.scope_id)
    if not scope:
        raise HTTPException(404, "未找到设计层级")
    project = db.get(Project, scope.project_id)
    if not project:
        raise HTTPException(404, "未找到项目")
    try:
        return await preview_implementation(db, project, scope, payload.instruction)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/implementations/approve", response_model=ImplementationRunRead)
async def approve_implementation(
    payload: ImplementationApproveRequest,
    db: Session = Depends(get_db),
) -> ImplementationRun:
    run = db.get(ImplementationRun, payload.run_id)
    if not run:
        raise HTTPException(404, "未找到实现任务")
    if run.status not in {JobStatus.queued, JobStatus.failed}:
        raise HTTPException(409, "实现任务已在运行或已经完成")
    job = Job(
        project_id=run.project_id,
        kind="implementation",
        status=JobStatus.queued,
        progress=0,
        message="组件实现任务已排队",
        result={"run_id": run.id, "scope_id": run.scope_id},
    )
    db.add(job)
    db.flush()
    reset_run_for_queue(run, job, "组件实现任务已排队")
    run.job_id = job.id
    db.commit()
    await event_bus.publish(
        {"type": "job.updated", "job": JobRead.model_validate(job).model_dump(mode="json")}
    )
    launch(run.id)
    return run


@router.post("/implementations/{run_id}/retry", response_model=ImplementationRunRead)
async def retry_implementation(
    run_id: str,
    db: Session = Depends(get_db),
) -> ImplementationRun:
    run = db.get(ImplementationRun, run_id)
    if not run:
        raise HTTPException(404, "未找到实现任务")
    if run.status != JobStatus.failed:
        raise HTTPException(409, "只有失败的实现任务可以重试")
    job = db.get(Job, run.job_id) if run.job_id else None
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
    if run.status != JobStatus.failed:
        raise HTTPException(409, "只有失败的实现任务可以重试")
    reset_run_for_queue(run, job, "组件实现任务已手动重试排队")
    db.commit()
    await event_bus.publish(
        {"type": "job.updated", "job": JobRead.model_validate(job).model_dump(mode="json")}
    )
    launch(run.id)
    return run


@router.post("/jobs/{job_id}/confirm-implementation-command", response_model=ImplementationRunRead)
async def confirm_implementation_command(
    job_id: str,
    db: Session = Depends(get_db),
) -> ImplementationRun:
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(404, "未找到任务")
    run = db.scalar(select(ImplementationRun).where(ImplementationRun.job_id == job.id))
    if not run:
        raise HTTPException(404, "未找到实现任务")
    if run.status != JobStatus.failed:
        raise HTTPException(409, "只有失败的实现任务可以继续")
    result = job.result if isinstance(job.result, dict) else {}
    failed_index = result.get("failed_command_index")
    if not isinstance(failed_index, int):
        raise HTTPException(409, "该失败任务没有可确认的命令")
    plan = ImplementationPlan.model_validate(run.plan)
    plan.commands = plan.commands[failed_index + 1 :]
    run.plan = plan.model_dump()
    reset_run_for_queue(run, job, "已确认失败命令，剩余验证任务已排队")
    db.commit()
    await event_bus.publish(
        {"type": "job.updated", "job": JobRead.model_validate(job).model_dump(mode="json")}
    )
    launch(run.id)
    return run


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
    if scope:
        scope.status = DesignStatus.implemented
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
    queued_run = db.scalar(select(ImplementationRun).where(ImplementationRun.job_id == job.id))
    if queued_run and queued_run.status == JobStatus.queued:
        queued_run.status = JobStatus.cancelled
    job.status = JobStatus.cancelled
    job.message = "用户已取消任务"
    db.commit()
    return job
