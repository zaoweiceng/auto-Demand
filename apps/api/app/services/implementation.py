import asyncio
import json
import os
import shlex
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import SessionLocal
from app.events import event_bus
from app.models import (
    CommandRun,
    DesignScope,
    DesignStatus,
    GitCheckpoint,
    ImplementationRun,
    Job,
    JobStatus,
    Project,
)
from app.schemas import ImplementationPlan
from app.services.design import active_provider, can_implement, graph_snapshot
from app.services.llm import OpenAICompatibleClient
from app.services.prompts import IMPLEMENTATION_PROMPT, PRODUCT_DESIGNER
from app.services.workspace import (
    commit_changes,
    ensure_git_branch,
    ensure_within,
    git_status,
    scan_repository,
)

ALLOWED_COMMANDS = {
    "uv",
    "python",
    "python3",
    "pytest",
    "pnpm",
    "npm",
    "npx",
    "node",
    "cargo",
    "go",
    "make",
    "git",
}
BLOCKED_TOKENS = {
    "rm",
    "sudo",
    "curl",
    "wget",
    "ssh",
    "scp",
    "chmod",
    "chown",
    "dd",
    "mkfs",
    "shutdown",
    "reboot",
}


async def preview_implementation(
    db: Session, project: Project, scope: DesignScope
) -> ImplementationRun:
    allowed, reason = can_implement(db, scope)
    if not allowed:
        raise ValueError(reason)
    repository = scan_repository(Path(project.path), max_files=300)
    client = OpenAICompatibleClient(active_provider(db))
    plan = await client.complete_json(
        system=PRODUCT_DESIGNER,
        prompt=IMPLEMENTATION_PROMPT.format(
            project=json.dumps(
                {
                    "name": project.name,
                    "goal": project.goal,
                    "description": project.description,
                },
                ensure_ascii=False,
            ),
            repository=json.dumps(repository, ensure_ascii=False)[:40_000],
            design=json.dumps(graph_snapshot(scope), ensure_ascii=False),
        ),
        schema=ImplementationPlan,
    )
    validate_plan(plan)
    run = ImplementationRun(
        project_id=project.id,
        scope_id=scope.id,
        status=JobStatus.queued,
        plan=plan.model_dump(),
        summary=plan.summary,
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


def validate_plan(plan: ImplementationPlan) -> None:
    total_lines = 0
    for operation in plan.files:
        if operation.get("action") not in {"create", "update"}:
            raise ValueError("Only create and update file operations are allowed")
        path = str(operation.get("path", ""))
        if not path or Path(path).is_absolute():
            raise ValueError(f"Invalid relative file path: {path}")
        content = operation.get("content")
        if not isinstance(content, str):
            raise ValueError(f"File operation for {path} must contain complete content")
        total_lines += len(content.splitlines())
    if total_lines > 300:
        raise ValueError("Implementation plan exceeds the 300-line operation limit")
    for command in plan.commands:
        validate_command(command)


def validate_command(command: str) -> list[str]:
    if any(token in command for token in ("&&", "||", ";", "|", ">", "<", "`", "$(")):
        raise ValueError(f"Shell operators are not allowed: {command}")
    argv = shlex.split(command)
    if not argv or argv[0] not in ALLOWED_COMMANDS:
        raise ValueError(f"Command is not allowed: {command}")
    if any(part in BLOCKED_TOKENS for part in argv):
        raise ValueError(f"Command contains a blocked operation: {command}")
    if argv[:2] == ["git", "clean"] or argv[:2] == ["git", "reset"]:
        raise ValueError(f"Destructive Git command is not allowed: {command}")
    return argv


async def execute_implementation(run_id: str) -> None:
    with SessionLocal() as db:
        run = db.get(ImplementationRun, run_id)
        if not run:
            return
        project = db.get(Project, run.project_id)
        scope = db.get(DesignScope, run.scope_id)
        if not project or not scope:
            return
        job = Job(
            project_id=project.id,
            kind="implementation",
            status=JobStatus.running,
            progress=5,
            message="Preparing project workspace",
        )
        db.add(job)
        db.flush()
        run.job_id = job.id
        run.status = JobStatus.running
        scope.status = DesignStatus.implementing
        db.commit()
        await publish_job(job)
        try:
            await _execute(db, project, scope, run, job)
        except asyncio.CancelledError:
            run.status = JobStatus.cancelled
            scope.status = DesignStatus.approved
            job.status = JobStatus.cancelled
            job.message = "Implementation cancelled"
            db.commit()
            await publish_job(job)
            raise
        except Exception as exc:
            run.status = JobStatus.failed
            scope.status = DesignStatus.failed
            job.status = JobStatus.failed
            job.error = str(exc)
            job.message = "Implementation failed"
            db.commit()
            await publish_job(job)


async def _execute(
    db: Session,
    project: Project,
    scope: DesignScope,
    run: ImplementationRun,
    job: Job,
) -> None:
    root = Path(project.path).resolve()
    status = git_status(root)
    if status["is_repository"] and status["dirty"]:
        raise ValueError("Project working tree must be clean before implementation")
    branch = ensure_git_branch(root, project.slug)
    project.git_branch = branch
    plan = ImplementationPlan.model_validate(run.plan)
    validate_plan(plan)
    for operation in plan.files:
        target = ensure_within(root, root / operation["path"])
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(operation["content"])
    job.progress = 45
    job.message = "Files written; running validation"
    db.commit()
    await publish_job(job)
    for command in plan.commands:
        result = await run_command(root, command)
        db.add(
            CommandRun(
                implementation_id=run.id,
                command=command,
                exit_code=result["exit_code"],
                output=result["output"],
            )
        )
        if result["exit_code"] != 0:
            raise RuntimeError(f"Command failed: {command}\n{result['output'][-2000:]}")
    sha = commit_changes(root, f"feat: implement {scope.name}")
    db.add(GitCheckpoint(implementation_id=run.id, commit_sha=sha, branch=branch))
    run.status = JobStatus.completed
    scope.status = DesignStatus.implemented
    job.status = JobStatus.completed
    job.progress = 100
    job.message = "Implementation completed"
    job.result = {"commit_sha": sha, "branch": branch}
    db.commit()
    await publish_job(job)


async def run_command(root: Path, command: str) -> dict[str, Any]:
    settings = get_settings()
    argv = validate_command(command)
    safe_env = {
        key: value
        for key, value in os.environ.items()
        if key in {"PATH", "HOME", "USER", "LANG", "LC_ALL", "TMPDIR"}
    }
    process = await asyncio.create_subprocess_exec(
        *argv,
        cwd=root,
        env=safe_env,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    try:
        output, _ = await asyncio.wait_for(
            process.communicate(), timeout=settings.command_timeout_seconds
        )
    except asyncio.CancelledError:
        process.kill()
        await process.wait()
        raise
    except TimeoutError:
        process.kill()
        await process.wait()
        raise RuntimeError(f"Command timed out: {command}") from None
    text = output.decode(errors="replace")[-settings.max_command_output :]
    return {"exit_code": process.returncode, "output": text}


async def publish_job(job: Job) -> None:
    await event_bus.publish(
        {
            "type": "job.updated",
            "job": {
                "id": job.id,
                "project_id": job.project_id,
                "kind": job.kind,
                "status": job.status.value,
                "progress": job.progress,
                "message": job.message,
                "error": job.error,
                "result": job.result,
            },
        }
    )
