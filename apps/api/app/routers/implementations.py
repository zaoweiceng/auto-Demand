import asyncio

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import (
    DesignScope,
    ImplementationRun,
    Job,
    JobStatus,
    Project,
)
from app.schemas import (
    ImplementationApproveRequest,
    ImplementationPreviewRequest,
    ImplementationRunRead,
    JobRead,
)
from app.services.implementation import execute_implementation, preview_implementation

router = APIRouter(tags=["implementation"])
running_tasks: dict[str, asyncio.Task] = {}


def launch(run_id: str) -> None:
    task = asyncio.create_task(execute_implementation(run_id))
    running_tasks[run_id] = task
    task.add_done_callback(lambda _: running_tasks.pop(run_id, None))


@router.post("/implementations/preview", response_model=ImplementationRunRead)
async def preview(
    payload: ImplementationPreviewRequest,
    db: Session = Depends(get_db),
) -> ImplementationRun:
    scope = db.get(DesignScope, payload.scope_id)
    if not scope:
        raise HTTPException(404, "Design scope not found")
    project = db.get(Project, scope.project_id)
    if not project:
        raise HTTPException(404, "Project not found")
    try:
        return await preview_implementation(db, project, scope)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/implementations/approve", response_model=ImplementationRunRead)
def approve_implementation(
    payload: ImplementationApproveRequest,
    db: Session = Depends(get_db),
) -> ImplementationRun:
    run = db.get(ImplementationRun, payload.run_id)
    if not run:
        raise HTTPException(404, "Implementation run not found")
    if run.status not in {JobStatus.queued, JobStatus.failed}:
        raise HTTPException(409, "Implementation is already running or completed")
    run.status = JobStatus.queued
    db.commit()
    launch(run.id)
    return run


@router.post("/implementations/{run_id}/retry", response_model=ImplementationRunRead)
def retry_implementation(
    run_id: str,
    db: Session = Depends(get_db),
) -> ImplementationRun:
    run = db.get(ImplementationRun, run_id)
    if not run:
        raise HTTPException(404, "Implementation run not found")
    if run.status != JobStatus.failed:
        raise HTTPException(409, "Only failed runs can be retried")
    run.status = JobStatus.queued
    db.commit()
    launch(run.id)
    return run


@router.get("/implementations/{run_id}", response_model=ImplementationRunRead)
def read_implementation(
    run_id: str,
    db: Session = Depends(get_db),
) -> ImplementationRun:
    run = db.get(ImplementationRun, run_id)
    if not run:
        raise HTTPException(404, "Implementation run not found")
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


@router.post("/jobs/{job_id}/cancel", response_model=JobRead)
def cancel_job(job_id: str, db: Session = Depends(get_db)) -> Job:
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(404, "Job not found")
    if job.status not in {JobStatus.queued, JobStatus.running}:
        raise HTTPException(409, "Job is no longer cancellable")
    for run_id, task in tuple(running_tasks.items()):
        run = db.get(ImplementationRun, run_id)
        if run and run.job_id == job.id:
            task.cancel()
            run.status = JobStatus.cancelled
    job.status = JobStatus.cancelled
    job.message = "Cancelled by user"
    db.commit()
    return job
