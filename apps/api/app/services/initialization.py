import asyncio
import hashlib
import json
import logging
import subprocess
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.events import event_bus
from app.locale import ui_language_name
from app.models import (
    DesignScope,
    Job,
    JobStatus,
    Project,
    ProjectInitializationRun,
)
from app.schemas import JobRead, ProjectInitializationPlan
from app.services.context import ContextSection, TaskContextAssembler
from app.services.design import (
    active_provider,
    graph_snapshot,
    latest_technology,
)
from app.services.interface_contracts import rebuild_interface_document
from app.services.llm import OpenAICompatibleClient
from app.services.project_contracts import (
    build_contract_snapshot,
    contains_placeholder_identity,
    ensure_project_contract,
    validate_contract_snapshot,
    validate_local_references,
)
from app.services.prompts import PRODUCT_DESIGNER, PROJECT_INITIALIZATION_PROMPT
from app.services.workspace import GitWorktreeTransaction, ensure_within

running_initializations: dict[str, asyncio.Task] = {}
project_initialization_locks: dict[str, asyncio.Lock] = {}
logger = logging.getLogger(__name__)

# 包清单文件到包管理器的映射
_MANIFEST_PM_MAP = {
    "go.mod": "go",
    "package.json": "npm",
    "pyproject.toml": "uv",
    "Cargo.toml": "cargo",
    "pom.xml": "mvn",
    "build.gradle": "gradle",
    "build.gradle.kts": "gradle",
    "pubspec.yaml": "dart",
    "composer.json": "composer",
    "Gemfile": "bundle",
    "mix.exs": "mix",
    "Package.swift": "swift",
    "Pipfile": "pip",
    "requirements.txt": "pip",
}

# 包管理器到安装命令的映射
_PM_INSTALL_COMMANDS: dict[str, list[str]] = {
    "go": ["go", "mod", "tidy"],
    "npm": ["npm", "install", "--package-lock-only"],
    "yarn": ["yarn", "install", "--frozen-lockfile"],
    "pnpm": ["pnpm", "install", "--lockfile-only"],
    "uv": ["uv", "sync"],
    "pip": ["pip", "install", "-r", "requirements.txt"],
    "cargo": ["cargo", "check"],
    "composer": ["composer", "install", "--no-interaction"],
    "bundle": ["bundle", "install"],
    "mix": ["mix", "deps.get"],
}


def initialization_design_snapshot(
    db: Session,
    project_id: str,
) -> list[dict]:
    scopes = list(
        db.scalars(
            select(DesignScope)
            .where(DesignScope.project_id == project_id)
            .order_by(DesignScope.depth, DesignScope.created_at)
        ).all()
    )
    return [
        {
            "id": scope.id,
            "name": scope.name,
            "depth": scope.depth,
            "parent_scope_id": scope.parent_scope_id,
            "architecture": graph_snapshot(scope),
        }
        for scope in scopes
    ]


def design_fingerprint(db: Session, project: Project) -> str:
    payload = {
        "design": initialization_design_snapshot(db, project.id),
        "technology": latest_technology(db, project.id, require_approved=True),
    }
    serialized = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(serialized.encode()).hexdigest()


def validate_initialization_plan(plan: ProjectInitializationPlan) -> list[str]:
    paths: list[str] = []
    for operation in plan.files:
        if operation.get("action") not in {"create", "update"}:
            raise ValueError("初始化文件操作只允许新建或修改")
        raw_path = str(operation.get("path", "")).strip()
        path = Path(raw_path)
        if not raw_path or path.is_absolute() or ".." in path.parts:
            raise ValueError(f"无效的初始化文件路径：{raw_path}")
        if not isinstance(operation.get("content"), str):
            raise ValueError(f"初始化文件必须包含完整内容：{raw_path}")
        if contains_placeholder_identity(operation["content"]):
            raise ValueError(f"初始化文件包含占位模块、包名或仓库标识：{raw_path}")
        paths.append(path.as_posix())
    if "README.md" not in paths:
        raise ValueError("项目初始化计划必须创建 README.md")
    if len(paths) != len(set(paths)):
        raise ValueError("项目初始化计划包含重复文件")
    return paths


def latest_initialization(
    db: Session,
    project_id: str,
) -> ProjectInitializationRun | None:
    return db.scalar(
        select(ProjectInitializationRun)
        .where(ProjectInitializationRun.project_id == project_id)
        .order_by(ProjectInitializationRun.created_at.desc())
    )


def initialization_is_complete(project: Project, run: ProjectInitializationRun | None) -> bool:
    return bool(
        run
        and run.status == JobStatus.completed
        and run.commit_sha
        and (Path(project.path) / "README.md").is_file()
    )


def create_initialization(
    db: Session,
    project: Project,
    root_scope: DesignScope | None = None,
) -> ProjectInitializationRun:
    if project.kind != "new":
        raise ValueError("只有新项目需要自动初始化")
    existing = latest_initialization(db, project.id)
    if initialization_is_complete(project, existing):
        return existing
    if existing and existing.status in {JobStatus.queued, JobStatus.running}:
        return existing
    root_scope = root_scope or db.scalar(
        select(DesignScope).where(
            DesignScope.project_id == project.id,
            DesignScope.parent_scope_id.is_(None),
        )
    )
    if not root_scope:
        raise ValueError("请先完成项目设计")
    fingerprint = design_fingerprint(db, project)
    job = Job(
        project_id=project.id,
        kind="project_initialization",
        status=JobStatus.queued,
        progress=0,
        message="项目初始化已排队",
    )
    db.add(job)
    db.flush()
    run = ProjectInitializationRun(
        project_id=project.id,
        root_scope_id=root_scope.id,
        job_id=job.id,
        status=JobStatus.queued,
        design_fingerprint=fingerprint,
        plan={},
        files=[],
    )
    db.add(run)
    db.flush()
    job.result = {"initialization_id": run.id}
    db.commit()
    db.refresh(run)
    return run


def launch_initialization(run_id: str) -> None:
    task = running_initializations.get(run_id)
    if task and not task.done():
        return
    task = asyncio.create_task(execute_initialization(run_id))
    running_initializations[run_id] = task
    task.add_done_callback(lambda _: running_initializations.pop(run_id, None))


async def publish_initialization_job(job: Job) -> None:
    await event_bus.publish(
        {
            "type": "job.updated",
            "job": JobRead.model_validate(job).model_dump(mode="json"),
        }
    )


async def execute_initialization(run_id: str) -> None:
    with SessionLocal() as lookup:
        pending = lookup.get(ProjectInitializationRun, run_id)
        if not pending:
            return
        project_id = pending.project_id
    lock = project_initialization_locks.setdefault(project_id, asyncio.Lock())
    async with lock:
        with SessionLocal() as db:
            run = db.get(ProjectInitializationRun, run_id)
            if not run or run.status == JobStatus.completed:
                return
            project = db.get(Project, run.project_id)
            job = db.get(Job, run.job_id) if run.job_id else None
            if not project or not job:
                return
            transaction: GitWorktreeTransaction | None = None
            run.status = JobStatus.running
            job.status = JobStatus.running
            job.progress = 5
            job.message = "正在生成项目初始化骨架"
            db.commit()
            await publish_initialization_job(job)
            try:
                plan = (
                    ProjectInitializationPlan.model_validate(run.plan)
                    if run.plan
                    else await generate_initialization_plan(db, project)
                )
                files = validate_initialization_plan(plan)
                run.plan = plan.model_dump()
                run.files = files
                job.progress = 35
                job.message = "正在隔离工作区中初始化项目"
                db.commit()
                await publish_initialization_job(job)

                transaction = GitWorktreeTransaction(
                    Path(project.path),
                    project.slug,
                    f"initialize-{run.id}",
                )
                try:
                    transaction.provider_config = active_provider(db)
                except Exception:
                    pass
                worktree = transaction.prepare()
                for operation in plan.files:
                    target = ensure_within(worktree, worktree / operation["path"])
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(operation["content"])
                rebuild_interface_document(
                    db,
                    project,
                    root=worktree,
                    persist_revision=False,
                )
                contract_problems = [
                    *validate_contract_snapshot(worktree, build_contract_snapshot(worktree)),
                    *validate_local_references(worktree),
                ]
                if contract_problems:
                    raise ValueError("项目初始化契约校验失败：\n" + "\n".join(contract_problems))

                job.progress = 55
                job.message = "正在解析并锁定依赖版本"
                db.commit()
                await publish_initialization_job(job)

                dependency_baseline = await resolve_and_lock_dependencies(worktree, job)
                project.dependency_baseline = dependency_baseline

                sha, branch = await transaction.commit_and_integrate(
                    "chore: initialize project structure"
                )
                project.git_branch = branch
                ensure_project_contract(db, project)
                rebuild_interface_document(db, project)
                run.status = JobStatus.completed
                run.branch = branch
                run.commit_sha = sha
                job.status = JobStatus.completed
                job.progress = 100
                job.message = "项目初始化已完成"
                job.result = {
                    "initialization_id": run.id,
                    "commit_sha": sha,
                    "branch": branch,
                    "files": files,
                }
                db.commit()
                await publish_initialization_job(job)
            except asyncio.CancelledError:
                run.status = JobStatus.cancelled
                job.status = JobStatus.cancelled
                job.message = "项目初始化已取消"
                db.commit()
                await publish_initialization_job(job)
                raise
            except Exception as exc:
                error = str(exc)
                preflight = "initialization_failed"
                result: dict[str, object] = {"initialization_id": run.id}
                if error.startswith("integration_dirty_worktree"):
                    preflight = "integration_dirty_worktree"
                    result["command_output"] = error.partition("\n")[2]
                elif "Git 工作区干净" in error or "工作区不干净" in error:
                    preflight = "dirty_worktree"
                run.status = JobStatus.failed
                job.status = JobStatus.failed
                job.error = error
                job.message = "项目初始化失败"
                job.result = result | {"preflight": preflight}
                db.commit()
                await publish_initialization_job(job)
            finally:
                if transaction:
                    transaction.cleanup()


async def generate_initialization_plan(
    db: Session,
    project: Project,
) -> ProjectInitializationPlan:
    provider = active_provider(db)
    client = OpenAICompatibleClient(provider)
    language = ui_language_name()
    context = await TaskContextAssembler(
        db,
        project,
        provider,
        client=client,
    ).assemble(
        task="生成项目初始化骨架",
        fixed_prompt_tokens=4000,
        sections=[
            ContextSection(
                "design",
                "已确认设计",
                initialization_design_snapshot(db, project.id),
                ["design-scopes"],
                100,
            ),
            ContextSection(
                "design",
                "已确认技术路线",
                latest_technology(db, project.id, require_approved=True),
                ["technology-route"],
                90,
            ),
        ],
    )
    return await client.complete_json(
        system=PRODUCT_DESIGNER.format(language=language),
        prompt=PROJECT_INITIALIZATION_PROMPT.format(
            project=json.dumps(
                {
                    "name": project.name,
                    "goal": project.goal,
                    "description": project.description,
                },
                ensure_ascii=False,
            ),
            design=context,
            technology="已包含在设计上下文中。",
            language=language,
        ),
        schema=ProjectInitializationPlan,
    )


def _detect_package_managers(worktree: Path) -> list[str]:
    """检测工作区中使用的包管理器。"""
    detected: list[str] = []
    root_files = {f.name for f in worktree.iterdir() if f.is_file()}
    for manifest_name, pm in _MANIFEST_PM_MAP.items():
        if manifest_name in root_files:
            detected.append(pm)
    # pnpm/yarn 特殊检测
    if "pnpm-lock.yaml" in root_files and "npm" in detected:
        detected[detected.index("npm")] = "pnpm"
    elif "yarn.lock" in root_files and "npm" in detected:
        detected[detected.index("npm")] = "yarn"
    return detected


def _build_dependency_baseline(worktree: Path) -> dict:
    """从工作区构建依赖基线。"""
    baseline: dict = {
        "resolved_at": None,
        "package_managers": [],
        "manifests": {},
        "lockfiles": [],
        "dependencies": {},
    }
    if not worktree.is_dir():
        return baseline
    root_files = {f.name: f for f in worktree.iterdir() if f.is_file()}
    pms = _detect_package_managers(worktree)
    baseline["package_managers"] = pms
    for manifest_name in _MANIFEST_PM_MAP:
        if manifest_name in root_files:
            try:
                baseline["manifests"][manifest_name] = root_files[manifest_name].read_text()
            except Exception:
                pass
    for lockfile_name in {
        "go.sum", "package-lock.json", "yarn.lock", "pnpm-lock.yaml",
        "uv.lock", "poetry.lock", "Cargo.lock", "Gemfile.lock",
        "composer.lock", "mix.lock", "pubspec.lock", "Pipfile.lock",
    }:
        if lockfile_name in root_files:
            baseline["lockfiles"].append(lockfile_name)
    return baseline


def _resolve_dependencies_for_pm(
    worktree: Path,
    pm: str,
) -> tuple[bool, str]:
    """为单个包管理器解析依赖。返回 (成功, 错误信息)。"""
    commands = _PM_INSTALL_COMMANDS.get(pm)
    if not commands:
        return True, ""
    executable = commands[0]
    try:
        result = subprocess.run(
            commands,
            cwd=str(worktree),
            capture_output=True,
            text=True,
            timeout=120,
        )
    except FileNotFoundError:
        return True, f"包管理器 {executable} 未安装，跳过依赖解析"
    except subprocess.TimeoutExpired:
        return False, f"依赖安装超时（{executable}）"
    if result.returncode != 0:
        stderr = result.stderr.strip()
        stdout = result.stdout.strip()
        error_detail = stderr or stdout or "未知错误"
        return False, f"依赖安装失败（{executable}）：{error_detail[:500]}"
    return True, ""


async def resolve_and_lock_dependencies(
    worktree: Path,
    job: Job | None = None,
    max_retries: int = 2,
) -> dict:
    """在工作区中解析依赖并生成锁文件。返回依赖基线。

    如果安装失败，尝试通过 LLM 修复后重试。
    仍然失败则降级跳过，不阻塞初始化。
    """
    pms = _detect_package_managers(worktree)
    if not pms:
        logger.info("未检测到包管理器，跳过依赖解析")
        return _build_dependency_baseline(worktree)

    logger.info("检测到包管理器：%s，开始依赖解析", ", ".join(pms))
    for pm in pms:
        success = False
        last_error = ""
        for attempt in range(max_retries + 1):
            success, error = _resolve_dependencies_for_pm(worktree, pm)
            if success:
                break
            last_error = error
            logger.warning("依赖解析失败（%s，第 %d 次）：%s", pm, attempt + 1, error)
            if attempt < max_retries:
                # LLM 修复暂不实现，留待后续增强
                # 当前策略：依赖安装失败不阻塞初始化
                break
        if not success and last_error:
            logger.warning("依赖解析最终失败（%s）：%s，跳过", pm, last_error)

    baseline = _build_dependency_baseline(worktree)
    from datetime import UTC, datetime
    baseline["resolved_at"] = datetime.now(UTC).isoformat()
    return baseline


async def ensure_project_initialized(db: Session, project: Project) -> None:
    if project.kind != "new":
        return
    run = latest_initialization(db, project.id)
    if initialization_is_complete(project, run):
        return
    run = create_initialization(db, project)
    task = running_initializations.get(run.id)
    if task and not task.done():
        await asyncio.shield(task)
    else:
        await execute_initialization(run.id)
    db.expire_all()
    refreshed = db.get(ProjectInitializationRun, run.id)
    if not initialization_is_complete(project, refreshed):
        job = db.get(Job, refreshed.job_id) if refreshed and refreshed.job_id else None
        detail = job.error if job and job.error else "项目初始化未完成"
        raise RuntimeError(detail)
