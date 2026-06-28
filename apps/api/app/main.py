from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select, update

from app import models  # noqa: F401
from app.config import get_settings
from app.db import SessionLocal, create_schema, migrate_schema
from app.events import event_bus
from app.locale import current_locale
from app.models import (
    DesignScope,
    DesignStatus,
    ImplementationBatch,
    ImplementationDependency,
    ImplementationRun,
    Job,
    JobStatus,
    Project,
    ProjectActionRun,
    ProjectInitializationRun,
)
from app.routers import (
    action_requests,
    change_sets,
    designs,
    implementations,
    project_actions,
    projects,
    repository_analyses,
    runtime,
    settings,
    workspace_features,
)
from app.services.action_requests import recover_action_requests
from app.services.design import repair_root_architecture_scopes
from app.services.project_actions import resume_queued_project_actions
from app.services.workspace import cleanup_managed_worktrees


def recover_interrupted_implementations(db) -> None:
    runs = list(
        db.scalars(
            select(ImplementationRun).where(
                ImplementationRun.status.in_([JobStatus.running, JobStatus.interrupted])
            )
        )
    )
    for run in runs:
        scope = db.get(DesignScope, run.scope_id)
        job = db.get(Job, run.job_id) if run.job_id else None
        restart_interruption = run.status == JobStatus.running or (
            run.status == JobStatus.interrupted
            and scope is not None
            and scope.status == DesignStatus.implementing
        )
        if not restart_interruption:
            continue
        run.status = JobStatus.interrupted
        run.stage = "failed"
        if scope and scope.status == DesignStatus.implementing:
            scope.status = DesignStatus.approved
            scope.implementation_status = "failed"
        if job:
            job.status = JobStatus.interrupted
            job.message = "应用重启导致任务中断，可从当前累计计划重试"
            job.error = None
            result = job.result if isinstance(job.result, dict) else {}
            job.result = result | {
                "run_id": run.id,
                "scope_id": run.scope_id,
                "preflight": "application_restart",
            }
        if run.batch_id:
            batch = db.get(ImplementationBatch, run.batch_id)
            if batch:
                batch.status = "blocked"


def _job_batch_id(job: Job) -> str | None:
    result = job.result if isinstance(job.result, dict) else {}
    return result.get("batch_id")


def recover_interrupted_implementation_previews(db) -> None:
    jobs = list(
        db.scalars(
            select(Job).where(
                Job.kind == "implementation_preview",
                Job.status.in_([JobStatus.running, JobStatus.interrupted]),
            )
        ).all()
    )
    for job in jobs:
        batch_id = _job_batch_id(job)
        batch = db.get(ImplementationBatch, batch_id) if batch_id else None
        if batch:
            dependencies = list(
                db.scalars(
                    select(ImplementationDependency).where(
                        ImplementationDependency.batch_id == batch.id
                    )
                ).all()
            )
            for dependency in dependencies:
                db.delete(dependency)
            runs = list(
                db.scalars(
                    select(ImplementationRun).where(ImplementationRun.batch_id == batch.id)
                ).all()
            )
            for run in runs:
                db.delete(run)
            batch.status = "failed"
            batch.impact_analysis = {
                "summary": "递归实现计划生成中断：应用重启导致任务中断，可输入修复意见后重试生成。",
                "affected": [],
                "error": "应用重启导致任务中断",
            }
        job.status = JobStatus.interrupted
        job.progress = max(job.progress, 1)
        job.message = "应用重启导致任务中断，可输入修复意见后重试生成"
        job.error = "应用重启导致任务中断"


def reconcile_legacy_implementation_state(db) -> None:
    scopes = list(db.scalars(select(DesignScope)).all())
    for scope in scopes:
        if scope.status == DesignStatus.implemented:
            scope.implementation_status = "up_to_date"
            scope.implemented_revision = scope.revision
        elif (
            scope.status == DesignStatus.implementing
            and scope.implementation_status == "not_started"
        ):
            scope.implementation_status = "running"


@asynccontextmanager
async def lifespan(_: FastAPI):
    if app_settings.run_migrations:
        migrate_schema()
    else:
        create_schema()
    with SessionLocal() as db:
        reconcile_legacy_implementation_state(db)
        repair_root_architecture_scopes(db)
        recover_interrupted_implementations(db)
        db.execute(
            update(Job)
            .where(Job.status == JobStatus.running)
            .values(
                status=JobStatus.interrupted,
                message="应用重启导致任务中断",
            )
        )
        recover_interrupted_implementation_previews(db)
        db.execute(
            update(models.RuntimeSession)
            .where(models.RuntimeSession.status == JobStatus.running)
            .values(status=JobStatus.interrupted)
        )
        db.execute(
            update(ProjectInitializationRun)
            .where(ProjectInitializationRun.status == JobStatus.running)
            .values(status=JobStatus.interrupted)
        )
        db.execute(
            update(ProjectActionRun)
            .where(ProjectActionRun.status == JobStatus.running)
            .values(
                status=JobStatus.interrupted,
                stage="failed",
                last_failure={
                    "exception_type": "ApplicationRestart",
                    "message": "应用重启导致项目功能任务中断，可从累计计划重试",
                },
            )
        )
        db.execute(
            update(models.RepositoryAnalysisRun)
            .where(models.RepositoryAnalysisRun.status.in_(["scanning", "enriching", "finalizing"]))
            .values(
                status="interrupted",
                message="应用重启导致仓库解析中断",
            )
        )
        db.commit()
        for project in db.query(Project).all():
            cleanup_managed_worktrees(Path(project.path))
    implementations.ensure_queue_worker()
    resume_queued_project_actions()
    recover_action_requests()
    yield


app_settings = get_settings()
app = FastAPI(
    title="AutoDemand API",
    version="0.1.0",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def capture_ui_language(request: Request, call_next):
    language = request.headers.get("accept-language", "zh-CN").split(",")[0]
    token = current_locale.set(language)
    try:
        return await call_next(request)
    finally:
        current_locale.reset(token)


for router in (
    settings.router,
    action_requests.router,
    change_sets.router,
    projects.router,
    repository_analyses.router,
    designs.router,
    implementations.router,
    project_actions.router,
    workspace_features.router,
    runtime.router,
):
    app.include_router(router, prefix=app_settings.api_prefix)


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.websocket(f"{app_settings.api_prefix}/events")
async def events(websocket: WebSocket) -> None:
    await websocket.accept()
    try:
        async for event in event_bus.subscribe():
            await websocket.send_json(event)
    except WebSocketDisconnect:
        pass


if app_settings.web_dist.is_dir():
    app.mount("/", StaticFiles(directory=app_settings.web_dist, html=True), name="web")
