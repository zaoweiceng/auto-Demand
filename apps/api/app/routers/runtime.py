import asyncio
import json
import os
import signal
import tomllib
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import SessionLocal, get_db
from app.events import event_bus
from app.models import JobStatus, Project, RuntimeSession, StartupConfig
from app.schemas import RuntimeSessionRead, StartupConfigRead, StartupConfigWrite
from app.services.implementation import validate_command
from app.services.workspace import ensure_within

router = APIRouter(tags=["runtime"])
runtime_tasks: dict[str, asyncio.Task] = {}
runtime_processes: dict[str, asyncio.subprocess.Process] = {}


def project_or_404(db: Session, project_id: str) -> Project:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "未找到项目")
    return project


def detected_configs(project: Project) -> list[dict]:
    root = Path(project.path)
    results: list[dict] = []
    package_path = root / "package.json"
    if package_path.is_file():
        try:
            package = json.loads(package_path.read_text(errors="replace"))
            scripts = package.get("scripts", {})
            for order, name in enumerate(("dev", "start", "serve")):
                if name in scripts:
                    results.append(
                        {
                            "name": f"Web · {name}",
                            "command": f"pnpm {name}",
                            "working_directory": ".",
                            "service_type": "frontend",
                            "sort_order": order,
                        }
                    )
                    break
        except (OSError, ValueError):
            pass
    pyproject_path = root / "pyproject.toml"
    if pyproject_path.is_file():
        try:
            pyproject = tomllib.loads(pyproject_path.read_text(errors="replace"))
            scripts = pyproject.get("project", {}).get("scripts", {})
            if scripts:
                first = next(iter(scripts))
                results.append(
                    {
                        "name": f"Python · {first}",
                        "command": f"uv run {first}",
                        "working_directory": ".",
                        "service_type": "backend",
                        "sort_order": len(results),
                    }
                )
        except (OSError, ValueError):
            pass
    workspace_package = root / "apps" / "web" / "package.json"
    api_pyproject = root / "apps" / "api" / "pyproject.toml"
    has_frontend = any(item["service_type"] == "frontend" for item in results)
    if workspace_package.is_file() and not has_frontend:
        results.append(
            {
                "name": "前端",
                "command": "pnpm --dir apps/web dev",
                "working_directory": ".",
                "service_type": "frontend",
                "sort_order": len(results),
            }
        )
    if api_pyproject.is_file():
        results.append(
            {
                "name": "后端 API",
                "command": "uv run --project apps/api uvicorn app.main:app --reload",
                "working_directory": ".",
                "service_type": "backend",
                "sort_order": len(results),
            }
        )
    return results


def ensure_detected(db: Session, project: Project) -> None:
    existing = db.scalar(
        select(StartupConfig.id).where(StartupConfig.project_id == project.id)
    )
    if existing:
        return
    for item in detected_configs(project):
        db.add(StartupConfig(project_id=project.id, detected=True, **item))
    db.commit()


@router.get("/projects/{project_id}/startup-configs", response_model=list[StartupConfigRead])
def list_configs(project_id: str, db: Session = Depends(get_db)) -> list[StartupConfig]:
    project = project_or_404(db, project_id)
    ensure_detected(db, project)
    return list(
        db.scalars(
            select(StartupConfig)
            .where(StartupConfig.project_id == project_id)
            .order_by(StartupConfig.sort_order, StartupConfig.created_at)
        ).all()
    )


@router.post("/projects/{project_id}/startup-configs", response_model=StartupConfigRead)
def create_config(
    project_id: str,
    payload: StartupConfigWrite,
    db: Session = Depends(get_db),
) -> StartupConfig:
    project_or_404(db, project_id)
    validate_runtime_command(payload.command)
    item = StartupConfig(project_id=project_id, detected=False, **payload.model_dump())
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


@router.put("/startup-configs/{config_id}", response_model=StartupConfigRead)
def update_config(
    config_id: str,
    payload: StartupConfigWrite,
    db: Session = Depends(get_db),
) -> StartupConfig:
    item = db.get(StartupConfig, config_id)
    if not item:
        raise HTTPException(404, "未找到启动配置")
    validate_runtime_command(payload.command)
    for key, value in payload.model_dump().items():
        setattr(item, key, value)
    item.detected = False
    db.commit()
    db.refresh(item)
    return item


@router.delete("/startup-configs/{config_id}", status_code=204)
def delete_config(config_id: str, db: Session = Depends(get_db)) -> None:
    item = db.get(StartupConfig, config_id)
    if not item:
        raise HTTPException(404, "未找到启动配置")
    active = db.scalar(
        select(RuntimeSession).where(
            RuntimeSession.config_id == item.id,
            RuntimeSession.status == JobStatus.running,
        )
    )
    if active:
        raise HTTPException(409, "请先停止该启动会话")
    db.delete(item)
    db.commit()


@router.get("/projects/{project_id}/runtime-sessions", response_model=list[RuntimeSessionRead])
def list_sessions(project_id: str, db: Session = Depends(get_db)) -> list[RuntimeSession]:
    project_or_404(db, project_id)
    return list(
        db.scalars(
            select(RuntimeSession)
            .where(RuntimeSession.project_id == project_id)
            .order_by(RuntimeSession.created_at.desc())
        ).all()
    )


def validate_runtime_command(command: str) -> list[str]:
    steps = validate_command(command)
    executable = [step.argv for step in steps if step.argv[0] != "cd"]
    if len(executable) != 1 or len(steps) != 1:
        raise ValueError("启动命令必须是单个进程，工作目录请单独配置")
    return executable[0]


@router.post("/startup-configs/{config_id}/start", response_model=RuntimeSessionRead)
async def start_runtime(
    config_id: str, db: Session = Depends(get_db)
) -> RuntimeSession:
    config = db.get(StartupConfig, config_id)
    if not config:
        raise HTTPException(404, "未找到启动配置")
    project = project_or_404(db, config.project_id)
    active = db.scalar(
        select(RuntimeSession).where(
            RuntimeSession.config_id == config.id,
            RuntimeSession.status == JobStatus.running,
        )
    )
    if active:
        return active
    try:
        validate_runtime_command(config.command)
        ensure_within(Path(project.path), Path(project.path) / config.working_directory)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    session = RuntimeSession(
        project_id=project.id,
        config_id=config.id,
        status=JobStatus.queued,
        log_text="",
    )
    db.add(session)
    db.commit()
    db.refresh(session)
    task = asyncio.create_task(run_runtime(session.id))
    runtime_tasks[session.id] = task
    task.add_done_callback(lambda _: runtime_tasks.pop(session.id, None))
    return session


async def emit_session(session: RuntimeSession, output: str | None = None) -> None:
    event = {
        "type": "runtime.session.updated",
        "session": RuntimeSessionRead.model_validate(session).model_dump(mode="json"),
    }
    if output is not None:
        event = {
            "type": "runtime.output",
            "session_id": session.id,
            "project_id": session.project_id,
            "output": output,
        }
    await event_bus.publish(event)


async def run_runtime(session_id: str) -> None:
    with SessionLocal() as db:
        session = db.get(RuntimeSession, session_id)
        if not session:
            return
        config = db.get(StartupConfig, session.config_id)
        project = db.get(Project, session.project_id)
        if not config or not project:
            return
        try:
            argv = validate_runtime_command(config.command)
            cwd = ensure_within(
                Path(project.path), Path(project.path) / config.working_directory
            )
            process = await asyncio.create_subprocess_exec(
                *argv,
                cwd=cwd,
                env={
                    key: value
                    for key, value in os.environ.items()
                    if key in {"PATH", "HOME", "USER", "LANG", "LC_ALL", "TMPDIR"}
                },
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                start_new_session=True,
            )
            runtime_processes[session.id] = process
            session.status = JobStatus.running
            session.pid = process.pid
            db.commit()
            await emit_session(session)
            assert process.stdout
            while chunk := await process.stdout.read(4096):
                text = chunk.decode(errors="replace")
                session.log_text = (session.log_text + text)[-get_settings().max_command_output :]
                db.commit()
                await emit_session(session, text)
            exit_code = await process.wait()
            session.exit_code = exit_code
            session.status = JobStatus.completed if exit_code == 0 else JobStatus.failed
            db.commit()
            await emit_session(session)
        except asyncio.CancelledError:
            session.status = JobStatus.cancelled
            db.commit()
            await emit_session(session)
            raise
        except Exception as exc:
            session.status = JobStatus.failed
            session.log_text = (session.log_text + f"\n{exc}\n")[
                -get_settings().max_command_output :
            ]
            db.commit()
            await emit_session(session)
        finally:
            runtime_processes.pop(session.id, None)


@router.post("/runtime-sessions/{session_id}/stop", response_model=RuntimeSessionRead)
async def stop_runtime(
    session_id: str, db: Session = Depends(get_db)
) -> RuntimeSession:
    session = db.get(RuntimeSession, session_id)
    if not session:
        raise HTTPException(404, "未找到启动会话")
    process = runtime_processes.get(session.id)
    if process and process.returncode is None:
        if os.name == "posix" and process.pid:
            os.killpg(process.pid, signal.SIGTERM)
        else:
            process.terminate()
        try:
            await asyncio.wait_for(process.wait(), timeout=5)
        except TimeoutError:
            if os.name == "posix" and process.pid:
                os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()
            await process.wait()
    task = runtime_tasks.get(session.id)
    if task and not task.done():
        task.cancel()
    session.status = JobStatus.cancelled
    db.commit()
    db.refresh(session)
    await emit_session(session)
    return session


@router.post("/runtime-sessions/{session_id}/restart", response_model=RuntimeSessionRead)
async def restart_runtime(
    session_id: str, db: Session = Depends(get_db)
) -> RuntimeSession:
    session = db.get(RuntimeSession, session_id)
    if not session:
        raise HTTPException(404, "未找到启动会话")
    config_id = session.config_id
    if session.status == JobStatus.running:
        await stop_runtime(session.id, db)
    return await start_runtime(config_id, db)
