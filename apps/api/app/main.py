from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from sqlalchemy import update

from app import models  # noqa: F401
from app.config import get_settings
from app.db import SessionLocal, create_schema, migrate_schema
from app.events import event_bus
from app.locale import current_locale
from app.models import ImplementationRun, Job, JobStatus
from app.routers import designs, implementations, projects, runtime, settings, workspace_features


@asynccontextmanager
async def lifespan(_: FastAPI):
    if app_settings.run_migrations:
        migrate_schema()
    else:
        create_schema()
    with SessionLocal() as db:
        db.execute(
            update(Job)
            .where(Job.status == JobStatus.running)
            .values(
                status=JobStatus.interrupted,
                message="应用重启导致任务中断",
            )
        )
        db.execute(
            update(models.RuntimeSession)
            .where(models.RuntimeSession.status == JobStatus.running)
            .values(status=JobStatus.interrupted)
        )
        db.execute(
            update(ImplementationRun)
            .where(ImplementationRun.status == JobStatus.running)
            .values(status=JobStatus.interrupted)
        )
        db.commit()
    implementations.ensure_queue_worker()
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
    projects.router,
    designs.router,
    implementations.router,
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
