import asyncio
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.events import event_bus
from app.locale import ui_language_name
from app.models import (
    DesignScope,
    DesignStatus,
    GitCheckpoint,
    ImplementationRun,
    Job,
    JobStatus,
    Project,
    ProjectActionCommandApproval,
    ProjectActionCommandRun,
    ProjectActionRun,
)
from app.schemas import JobRead, ProjectActionPlan
from app.services.design import (
    active_provider,
    graph_snapshot,
    latest_technology,
    shared_context,
)
from app.services.implementation import (
    assess_command_risks,
    classify_command,
    command_hash,
    refresh_batch_status,
    refresh_dependent_jobs,
    run_command,
)
from app.services.llm import OpenAICompatibleClient
from app.services.project_contracts import (
    build_contract_snapshot,
    ensure_project_contract,
    validate_contract_snapshot,
    validate_local_references,
)
from app.services.prompts import (
    PRODUCT_DESIGNER,
    PROJECT_ACTION_PROMPT,
    PROJECT_ACTION_REPAIR_PROMPT,
)
from app.services.workspace import (
    GitWorktreeTransaction,
    ensure_within,
    scan_repository,
)

ACTION_CATALOG = {
    "readme": ("README 文档", "根据当前项目完整重建根目录 README.md"),
    "documentation": ("项目文档", "生成或更新 doc/ 下的架构、设计、实现、接口和开发文档"),
    "health_check": ("项目健康检查", "检查项目结构、质量、测试与维护风险并生成报告"),
    "quality": ("测试与代码质量", "完善测试、Lint、格式化及代码质量配置"),
    "dependency_audit": ("依赖审计", "审计依赖、锁文件与已知结构问题并生成必要修复"),
    "ci_cd": ("CI/CD", "生成或更新持续集成与交付配置"),
    "release": ("发布准备", "准备变更日志、发布清单和版本检查"),
    "license_security": ("许可证与安全", "生成或更新许可证、安全规范和 SECURITY.md"),
    "contract_repair": (
        "项目契约修复",
        "统一模块标识、workspace、公共类型、接口、Schema、依赖清单及全部消费者",
    ),
    "custom": ("自定义项目任务", "按自然语言要求执行跨模块项目级维护或重构"),
}
DOCUMENT_ACTIONS = {"readme", "documentation", "health_check"}
running_project_actions: dict[str, asyncio.Task] = {}


def project_snapshot(db: Session, project: Project) -> list[dict[str, Any]]:
    scopes = list(
        db.scalars(
            select(DesignScope)
            .where(DesignScope.project_id == project.id)
            .order_by(DesignScope.depth, DesignScope.created_at)
        ).all()
    )
    return [
        {
            "scope_id": scope.id,
            "name": scope.name,
            "depth": scope.depth,
            "parent_scope_id": scope.parent_scope_id,
            "status": scope.status.value,
            "implementation_status": scope.implementation_status,
            "graph": graph_snapshot(scope),
        }
        for scope in scopes
    ]


def source_fingerprint(project: Project) -> str:
    root = Path(project.path)
    rows: list[str] = []
    if root.exists():
        for path in sorted(root.rglob("*")):
            if not path.is_file() or ".git" in path.parts:
                continue
            relative = path.relative_to(root)
            stat = path.stat()
            rows.append(f"{relative}:{stat.st_size}:{stat.st_mtime_ns}")
    return hashlib.sha256("\n".join(rows).encode()).hexdigest()


def existing_documents(project: Project) -> dict[str, str]:
    root = Path(project.path)
    targets = [root / "README.md"]
    doc_root = root / "doc"
    if doc_root.is_dir():
        targets.extend(sorted(doc_root.glob("*.md")))
    result: dict[str, str] = {}
    for path in targets:
        if path.is_file():
            result[path.relative_to(root).as_posix()] = path.read_text(
                errors="replace"
            )[:30_000]
    return result


def validate_project_action_plan(plan: ProjectActionPlan) -> None:
    seen: set[str] = set()
    for operation in plan.files:
        action = operation.get("action")
        raw_path = str(operation.get("path") or "").strip()
        path = Path(raw_path)
        if action not in {"create", "update", "delete"}:
            raise ValueError("项目任务文件操作只允许 create、update 或 delete")
        if (
            not raw_path
            or path.is_absolute()
            or ".." in path.parts
            or path.parts[0] == ".git"
        ):
            raise ValueError(f"无效的项目任务文件路径：{raw_path}")
        if raw_path in seen:
            raise ValueError(f"项目任务包含重复文件：{raw_path}")
        if action != "delete" and not isinstance(operation.get("content"), str):
            raise ValueError(f"文件操作必须包含完整内容：{raw_path}")
        seen.add(raw_path)
    for command in plan.commands:
        risk, reason = classify_command(command)
        if risk == "forbidden":
            raise ValueError(reason)


async def generate_project_action_plan(
    db: Session,
    project: Project,
    action_type: str,
    instruction: str,
    license_type: str | None = None,
) -> ProjectActionPlan:
    if action_type not in ACTION_CATALOG:
        raise ValueError("未知的项目功能类型")
    if action_type == "custom" and not instruction.strip():
        raise ValueError("自定义项目任务必须填写具体要求")
    if (
        action_type == "license_security"
        and not license_type
        and "许可证类型：" not in instruction
    ):
        raise ValueError("生成许可证前必须选择许可证类型")
    plan = await OpenAICompatibleClient(active_provider(db)).complete_json(
        system=PRODUCT_DESIGNER.format(language=ui_language_name()),
        prompt=PROJECT_ACTION_PROMPT.format(
            project=json.dumps(
                {
                    "id": project.id,
                    "name": project.name,
                    "goal": project.goal,
                    "description": project.description,
                    "kind": project.kind,
                },
                ensure_ascii=False,
            ),
            action_type=action_type,
            instruction=instruction.strip() or ACTION_CATALOG[action_type][1],
            design=json.dumps(project_snapshot(db, project), ensure_ascii=False)[
                :60_000
            ],
            technology=json.dumps(
                latest_technology(db, project.id), ensure_ascii=False
            )[:20_000],
            shared=json.dumps(
                shared_context(db, project.id), ensure_ascii=False
            )[:20_000],
            contract=json.dumps(
                ensure_project_contract(db, project).snapshot,
                ensure_ascii=False,
            )[:30_000],
            repository=json.dumps(
                scan_repository(Path(project.path), max_files=500),
                ensure_ascii=False,
            )[:60_000],
            documents=json.dumps(existing_documents(project), ensure_ascii=False)[
                :60_000
            ],
            license_type=license_type or "未选择",
            language=ui_language_name(),
        ),
        schema=ProjectActionPlan,
    )
    validate_project_action_plan(plan)
    return plan


def launch_project_action(run_id: str) -> None:
    task = running_project_actions.get(run_id)
    if task and not task.done():
        return
    task = asyncio.create_task(execute_project_action(run_id))
    running_project_actions[run_id] = task
    task.add_done_callback(lambda _: running_project_actions.pop(run_id, None))


async def publish_project_action(job: Job, project_id: str) -> None:
    await event_bus.publish(
        {"type": "job.updated", "job": JobRead.model_validate(job).model_dump(mode="json")}
    )
    await event_bus.publish(
        {"type": "project-actions.updated", "project_id": project_id}
    )


def upgraded_implementation_id(job: Job) -> str | None:
    result = job.result if isinstance(job.result, dict) else {}
    value = result.get("upgraded_from_implementation_id")
    return str(value) if value else None


def complete_upgraded_implementation(
    db: Session,
    project_job: Job,
    sha: str,
    branch: str,
) -> None:
    run_id = upgraded_implementation_id(project_job)
    if not run_id:
        return
    original = db.get(ImplementationRun, run_id)
    if not original:
        return
    original.status = JobStatus.completed
    original.stage = "completed"
    original.last_failure = None
    scope = db.get(DesignScope, original.scope_id)
    if scope:
        scope.status = DesignStatus.implemented
        scope.implementation_status = "up_to_date"
        scope.implemented_revision = original.design_revision
    original_job = db.get(Job, original.job_id) if original.job_id else None
    if original_job:
        original_job.status = JobStatus.completed
        original_job.progress = 100
        original_job.error = None
        original_job.message = "升级后的项目任务已完成，原组件任务已满足"
        result = (
            original_job.result
            if isinstance(original_job.result, dict)
            else {}
        )
        original_job.result = result | {
            "commit_sha": sha,
            "branch": branch,
            "upgraded_project_action_id": project_job.result.get(
                "project_action_id"
            ),
        }
    db.add(
        GitCheckpoint(
            implementation_id=original.id,
            commit_sha=sha,
            branch=branch,
        )
    )
    refresh_batch_status(db, original)
    refresh_dependent_jobs(db, original)


def fail_upgraded_implementation(
    db: Session,
    project_job: Job,
    error: str,
) -> None:
    run_id = upgraded_implementation_id(project_job)
    if not run_id:
        return
    original = db.get(ImplementationRun, run_id)
    if not original:
        return
    original.status = JobStatus.failed
    original.stage = "failed"
    original.last_failure = {
        "exception_type": "UpgradedTaskFailure",
        "message": error,
    }
    scope = db.get(DesignScope, original.scope_id)
    if scope:
        scope.status = DesignStatus.approved
        scope.implementation_status = "failed"
    original_job = db.get(Job, original.job_id) if original.job_id else None
    if original_job:
        original_job.status = JobStatus.failed
        original_job.error = error
        original_job.message = "升级后的项目任务失败"
    refresh_batch_status(db, original)
    refresh_dependent_jobs(db, original)


def earlier_implementation_is_active(db: Session, run: ProjectActionRun) -> bool:
    return (
        db.scalar(
            select(ImplementationRun.id).where(
                ImplementationRun.project_id == run.project_id,
                ImplementationRun.created_at <= run.created_at,
                ImplementationRun.status.in_([JobStatus.queued, JobStatus.running]),
            )
        )
        is not None
    )


def pending_approval(
    db: Session, run: ProjectActionRun, command: str
) -> ProjectActionCommandApproval | None:
    digest = command_hash(command)
    return db.scalar(
        select(ProjectActionCommandApproval).where(
            ProjectActionCommandApproval.project_action_id == run.id,
            ProjectActionCommandApproval.command_hash == digest,
        )
    )


async def repair_project_action_plan(
    db: Session,
    project: Project,
    run: ProjectActionRun,
    plan: ProjectActionPlan,
    failure: dict[str, Any],
) -> ProjectActionPlan:
    repaired = await OpenAICompatibleClient(active_provider(db)).complete_json(
        system=PRODUCT_DESIGNER.format(language=ui_language_name()),
        prompt=PROJECT_ACTION_REPAIR_PROMPT.format(
            plan=json.dumps(plan.model_dump(), ensure_ascii=False)[:60_000],
            repository=json.dumps(
                scan_repository(Path(project.path), max_files=500),
                ensure_ascii=False,
            )[:60_000],
            failure=json.dumps(failure, ensure_ascii=False)[:20_000],
            repair_round=run.repair_attempts + 1,
            language=ui_language_name(),
        ),
        schema=ProjectActionPlan,
    )
    validate_project_action_plan(repaired)
    return repaired


async def execute_project_action(run_id: str) -> None:
    transaction: GitWorktreeTransaction | None = None
    with SessionLocal() as db:
        run = db.get(ProjectActionRun, run_id)
        if not run or run.status not in {JobStatus.queued, JobStatus.interrupted}:
            return
        project = db.get(Project, run.project_id)
        job = db.get(Job, run.job_id) if run.job_id else None
        if not project or not job:
            return
        while earlier_implementation_is_active(db, run):
            job.message = "等待较早的组件实现任务完成"
            db.commit()
            await publish_project_action(job, project.id)
            await asyncio.sleep(1)
            db.expire_all()
            run = db.get(ProjectActionRun, run_id)
            if not run or run.status == JobStatus.cancelled:
                return
        run.status = JobStatus.running
        run.stage = "preparing"
        run.attempts += 1
        job.status = JobStatus.running
        job.progress = 5
        job.message = "正在准备项目级隔离工作区"
        db.commit()
        await publish_project_action(job, project.id)
        try:
            plan = ProjectActionPlan.model_validate(run.plan)
            excluded = set(run.excluded_files or [])
            while True:
                transaction = GitWorktreeTransaction(
                    Path(project.path), project.slug, f"project-action-{run.id}"
                )
                worktree = transaction.prepare()
                run.stage = "writing"
                job.progress = 25
                job.message = "正在应用项目级文件变更"
                db.commit()
                await publish_project_action(job, project.id)
                for operation in plan.files:
                    raw_path = str(operation["path"])
                    if raw_path in excluded:
                        continue
                    target = ensure_within(worktree, worktree / raw_path)
                    if operation["action"] == "delete":
                        if target.is_file():
                            target.unlink()
                        continue
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(str(operation.get("content") or ""))
                failure: dict[str, Any] | None = None
                contract_problems = [
                    *validate_contract_snapshot(
                        worktree, build_contract_snapshot(worktree)
                    ),
                    *validate_local_references(worktree),
                ]
                if contract_problems:
                    failure = {
                        "exit_code": 126,
                        "output": "\n".join(contract_problems),
                        "exception_type": "ContractViolation",
                        "message": "项目级变更造成模块、接口或本地引用契约不一致",
                    }
                run.stage = "validation"
                job.progress = 55
                job.message = "正在验证项目级变更"
                db.commit()
                await publish_project_action(job, project.id)
                for command in plan.commands if not failure else []:
                    risk, reason = classify_command(command)
                    if risk == "forbidden":
                        failure = {
                            "failed_command": command,
                            "exception_type": "ForbiddenCommand",
                            "message": reason,
                        }
                        break
                    if risk == "approval_required":
                        if run.auto_command_review:
                            decision = (
                                await assess_command_risks(
                                    db, project, [command]
                                )
                            )[0]
                            if decision.risk == "safe":
                                risk = "safe"
                        approval = pending_approval(db, run, command)
                        if risk == "approval_required" and not approval:
                            approval = ProjectActionCommandApproval(
                                project_action_id=run.id,
                                command=command,
                                command_hash=command_hash(command),
                                reason=reason,
                                impact="可能修改项目依赖、配置或访问外部资源",
                            )
                            db.add(approval)
                            db.flush()
                        if risk == "approval_required" and approval.status != "approved":
                            run.status = JobStatus.interrupted
                            run.stage = "waiting_approval"
                            job.status = JobStatus.interrupted
                            job.message = "项目任务等待高风险命令审批"
                            previous_result = (
                                job.result
                                if isinstance(job.result, dict)
                                else {}
                            )
                            job.result = previous_result | {
                                "project_action_id": run.id
                            }
                            db.commit()
                            await publish_project_action(job, project.id)
                            transaction.cleanup()
                            return
                    result = await run_command(worktree, command, approved=risk != "safe")
                    db.add(
                        ProjectActionCommandRun(
                            project_action_id=run.id,
                            command=command,
                            exit_code=result.get("exit_code"),
                            output=str(result.get("output") or ""),
                        )
                    )
                    approval = pending_approval(db, run, command)
                    if approval and approval.status == "approved":
                        approval.status = (
                            "executed" if result.get("exit_code") == 0 else "failed"
                        )
                        approval.executed_at = datetime.now(UTC)
                        approval.exit_code = result.get("exit_code")
                        approval.execution_output = str(result.get("output") or "")
                    if result.get("exit_code") != 0:
                        failure = result | {"failed_command": command}
                        break
                if not failure:
                    break
                transaction.cleanup()
                transaction = None
                run.last_failure = failure
                if run.repair_attempts >= run.max_repairs:
                    raise RuntimeError(str(failure.get("message") or failure))
                repaired = await repair_project_action_plan(
                    db, project, run, plan, failure
                )
                run.repair_attempts += 1
                run.plan = repaired.model_dump()
                plan = repaired
                job.message = f"正在执行项目任务自动修复 {run.repair_attempts}/{run.max_repairs}"
                db.commit()
                await publish_project_action(job, project.id)
            run.stage = "integration"
            job.progress = 85
            job.message = "正在集成项目级变更"
            db.commit()
            sha, branch = transaction.commit_and_integrate(
                f"chore: {plan.title[:60]}"
            )
            run.status = JobStatus.completed
            run.stage = "completed"
            run.commit_sha = sha
            run.branch = branch
            run.impact_analysis = plan.impact_analysis
            run.last_failure = None
            ensure_project_contract(db, project)
            job.status = JobStatus.completed
            job.progress = 100
            job.message = f"项目功能已完成：{plan.title}"
            job.result = {
                "project_action_id": run.id,
                "commit_sha": sha,
                "branch": branch,
                **(
                    {
                        "upgraded_from_implementation_id": upgraded_implementation_id(
                            job
                        )
                    }
                    if upgraded_implementation_id(job)
                    else {}
                ),
            }
            complete_upgraded_implementation(db, job, sha, branch)
            if not bool(plan.impact_analysis.get("documentation_only")):
                allowed_ids = set(
                    db.scalars(
                        select(DesignScope.id).where(
                            DesignScope.project_id == project.id
                        )
                    ).all()
                )
                for item in plan.impact_analysis.get("affected", []):
                    scope_id = str(item.get("scope_id") or "")
                    if scope_id not in allowed_ids:
                        continue
                    scope = db.get(DesignScope, scope_id)
                    if scope:
                        scope.implementation_status = "changes_pending"
                        if scope.status == DesignStatus.implemented:
                            scope.status = DesignStatus.awaiting_approval
            db.commit()
            await publish_project_action(job, project.id)
        except asyncio.CancelledError:
            run.status = JobStatus.cancelled
            run.stage = "failed"
            job.status = JobStatus.cancelled
            job.message = "项目功能任务已取消"
            db.commit()
            await publish_project_action(job, project.id)
            raise
        except Exception as exc:
            run.status = JobStatus.failed
            run.stage = "failed"
            run.last_failure = run.last_failure or {
                "exception_type": type(exc).__name__,
                "message": str(exc),
            }
            job.status = JobStatus.failed
            job.error = str(exc)
            job.message = "项目功能任务失败"
            previous_result = (
                job.result if isinstance(job.result, dict) else {}
            )
            job.result = previous_result | {"project_action_id": run.id}
            fail_upgraded_implementation(db, job, str(exc))
            db.commit()
            await publish_project_action(job, project.id)
        finally:
            if transaction:
                transaction.cleanup()
