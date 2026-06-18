import asyncio
import json
import os
import shlex
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import SessionLocal
from app.events import event_bus
from app.locale import ui_language_name
from app.models import (
    CommandRun,
    DesignScope,
    DesignStatus,
    GitCheckpoint,
    ImplementationRun,
    Job,
    JobStatus,
    Project,
    SharedResource,
)
from app.schemas import ImplementationPlan
from app.services.design import (
    active_provider,
    can_implement,
    graph_snapshot,
    latest_technology,
    shared_context,
)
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
    "ls",
    "test",
    "echo",
    "flutter",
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

ROOT_ORGANIZATION_FILES = {
    "README.md",
    "package.json",
    "pubspec.yaml",
    "pyproject.toml",
    "Cargo.toml",
    "go.mod",
    "pom.xml",
    "build.gradle",
    "Makefile",
    "index.html",
}


@dataclass(frozen=True)
class CommandStep:
    argv: list[str]


async def preview_implementation(
    db: Session,
    project: Project,
    scope: DesignScope,
    instruction: str = "",
) -> ImplementationRun:
    allowed, reason = can_implement(db, scope)
    if not allowed:
        raise ValueError(reason)
    repository = scan_repository(Path(project.path), max_files=300)
    client = OpenAICompatibleClient(active_provider(db))
    language = ui_language_name()
    plan = await client.complete_json(
        system=PRODUCT_DESIGNER.format(language=language),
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
            technology=json.dumps(
                latest_technology(db, project.id, require_approved=True),
                ensure_ascii=False,
            ),
            shared=json.dumps(shared_context(db, project.id), ensure_ascii=False)[:20_000],
            instruction=instruction.strip() or "无额外修改意见。",
            language=language,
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
    paths: list[Path] = []
    for operation in plan.files:
        if operation.get("action") not in {"create", "update"}:
            raise ValueError("文件操作只允许新建或修改")
        path = str(operation.get("path", ""))
        normalized_path = Path(path)
        if not path or normalized_path.is_absolute() or ".." in normalized_path.parts:
            raise ValueError(f"无效的相对文件路径：{path}")
        content = operation.get("content")
        if not isinstance(content, str):
            raise ValueError(f"文件操作必须包含完整内容：{path}")
        paths.append(normalized_path)
    validate_project_structure(paths)
    for command in plan.commands:
        validate_command(command)


def validate_project_structure(paths: list[Path]) -> None:
    implementation_files = [
        path
        for path in paths
        if path.name not in ROOT_ORGANIZATION_FILES
        and not path.name.startswith(".")
    ]
    root_files = [path for path in implementation_files if len(path.parts) == 1]
    organized_files = [path for path in implementation_files if len(path.parts) > 1]
    if len(implementation_files) >= 2 and root_files and not organized_files:
        root_names = "、".join(path.as_posix() for path in root_files)
        raise ValueError(
            "实现文件不能全部写入项目根目录，请使用 src/、lib/、assets/、tests/ "
            f"等目录组织代码：{root_names}"
        )


def is_project_root_placeholder(path: str) -> bool:
    return path.strip().rstrip("/") in {
        "/path/to/project",
        "path/to/project",
        "<project>",
        "<project-root>",
        "$PROJECT_ROOT",
        "${PROJECT_ROOT}",
    }


def validate_command(command: str) -> list[CommandStep]:
    if any(token in command for token in ("||", ";", "|", ">", "<", "`", "$(")):
        raise ValueError(f"命令中不允许使用 Shell 组合操作符：{command}")
    steps: list[CommandStep] = []
    for segment in command.split("&&"):
        argv = shlex.split(segment.strip())
        if not argv:
            raise ValueError(f"无效的验证命令：{command}")
        if argv[0] == "cd":
            if len(argv) != 2:
                raise ValueError(f"不允许执行该命令：{command}")
            if is_project_root_placeholder(argv[1]):
                continue
            path = Path(argv[1])
            if path.is_absolute() or ".." in path.parts:
                raise ValueError(f"不允许切换到项目目录之外：{command}")
            steps.append(CommandStep(argv=argv))
            continue
        if argv[0] not in ALLOWED_COMMANDS:
            raise ValueError(f"不允许执行该命令：{command}")
        if any(part in BLOCKED_TOKENS for part in argv):
            raise ValueError(f"命令包含被禁止的操作：{command}")
        if argv[:2] == ["git", "clean"] or argv[:2] == ["git", "reset"]:
            raise ValueError(f"不允许执行破坏性 Git 命令：{command}")
        steps.append(CommandStep(argv=argv))
    return steps


async def execute_implementation(run_id: str) -> None:
    with SessionLocal() as db:
        run = db.get(ImplementationRun, run_id)
        if not run:
            return
        project = db.get(Project, run.project_id)
        scope = db.get(DesignScope, run.scope_id)
        if not project or not scope:
            return
        job = db.get(Job, run.job_id) if run.job_id else None
        if not job:
            job = Job(
                project_id=project.id,
                kind="implementation",
                result={"run_id": run.id, "scope_id": scope.id},
            )
            db.add(job)
            db.flush()
        run.job_id = job.id
        run.status = JobStatus.running
        job.status = JobStatus.running
        job.progress = 5
        job.message = "正在准备项目工作区"
        job.result = {"run_id": run.id, "scope_id": scope.id}
        db.commit()
        await publish_job(job)
        try:
            ensure_workspace_ready(Path(project.path).resolve(), run, scope, job)
            scope.status = DesignStatus.implementing
            db.commit()
            await publish_job(job)
            await _execute(db, project, scope, run, job)
        except asyncio.CancelledError:
            db.refresh(run)
            db.refresh(scope)
            if run.status == JobStatus.completed or scope.status == DesignStatus.implemented:
                return
            run.status = JobStatus.cancelled
            scope.status = DesignStatus.approved
            job.status = JobStatus.cancelled
            job.message = "实现任务已取消"
            db.commit()
            await publish_job(job)
            raise
        except Exception as exc:
            run.status = JobStatus.failed
            scope.status = DesignStatus.approved
            job.status = JobStatus.failed
            job.error = str(exc)
            job.message = "组件实现失败"
            result = job.result if isinstance(job.result, dict) else {}
            job.result = result | {"run_id": run.id, "scope_id": scope.id}
            db.commit()
            await publish_job(job)


def ensure_workspace_ready(
    root: Path,
    run: ImplementationRun,
    scope: DesignScope,
    job: Job,
) -> None:
    status = git_status(root)
    if status["is_repository"] and status["dirty"]:
        changes = str(status.get("changes") or "")
        job.result = {
            "run_id": run.id,
            "scope_id": scope.id,
            "failed_command": "git status --porcelain",
            "exit_code": 1,
            "command_output": changes,
            "preflight": "dirty_worktree",
        }
        raise ValueError("实现前必须保持项目 Git 工作区干净")


async def _execute(
    db: Session,
    project: Project,
    scope: DesignScope,
    run: ImplementationRun,
    job: Job,
) -> None:
    root = Path(project.path).resolve()
    branch = ensure_git_branch(root, project.slug)
    project.git_branch = branch
    plan = ImplementationPlan.model_validate(run.plan)
    validate_plan(plan)
    for operation in plan.files:
        target = ensure_within(root, root / operation["path"])
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(operation["content"])
    job.progress = 45
    job.message = "文件已写入，正在执行验证"
    db.commit()
    await publish_job(job)
    for index, command in enumerate(plan.commands):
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
            job.result = {
                "run_id": run.id,
                "scope_id": scope.id,
                "failed_command": command,
                "failed_command_index": index,
                "exit_code": result["exit_code"],
                "command_output": result["output"],
            }
            db.commit()
            raise RuntimeError(f"验证命令执行失败：{command}\n{result['output'][-2000:]}")
    sha = commit_changes(root, f"feat: implement {scope.name}")
    db.add(GitCheckpoint(implementation_id=run.id, commit_sha=sha, branch=branch))
    run.status = JobStatus.completed
    scope.status = DesignStatus.implemented
    job.status = JobStatus.completed
    job.progress = 100
    job.message = "组件实现与验证已完成"
    job.result = {"run_id": run.id, "scope_id": scope.id, "commit_sha": sha, "branch": branch}
    for resource in db.scalars(
        select(SharedResource).where(
            SharedResource.project_id == project.id,
            SharedResource.provider == scope.name,
        )
    ).all():
        resource.implementation_status = "implemented"
    db.commit()
    await publish_job(job)


async def run_command(root: Path, command: str) -> dict[str, Any]:
    settings = get_settings()
    steps = validate_command(command)
    safe_env = {
        key: value
        for key, value in os.environ.items()
        if key in {"PATH", "HOME", "USER", "LANG", "LC_ALL", "TMPDIR"}
    }
    cwd = root
    output_parts: list[str] = []
    last_exit_code = 0
    for step in steps:
        argv = step.argv
        if argv[0] == "cd":
            cwd = ensure_within(root, cwd / argv[1])
            if not cwd.is_dir():
                raise RuntimeError(f"验证命令目录不存在：{argv[1]}")
            continue
        process = await asyncio.create_subprocess_exec(
            *argv,
            cwd=cwd,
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
            raise RuntimeError(f"命令执行超时：{command}") from None
        text = output.decode(errors="replace")
        if text:
            output_parts.append(text)
        last_exit_code = int(process.returncode or 0)
        if last_exit_code != 0:
            break
    combined_output = "".join(output_parts)[-settings.max_command_output :]
    return {"exit_code": last_exit_code, "output": combined_output}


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
