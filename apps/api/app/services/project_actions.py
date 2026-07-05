import asyncio
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.events import event_bus
from app.locale import ui_language_name
from app.models import (
    ActionRequest,
    DesignNode,
    DesignScope,
    DesignStatus,
    GitCheckpoint,
    ImplementationRun,
    Job,
    JobStatus,
    Project,
    ProjectActionCommandApproval,
    ProjectActionCommandRun,
    ProjectActionRepairRound,
    ProjectActionRun,
)
from app.schemas import (
    ImplementationSolutionOptions,
    JobRead,
    ProjectActionPlan,
    ValidationCommand,
)
from app.services.capabilities import (
    apply_capability_changes,
    capability_snapshot,
    reconcile_capabilities_from_repository,
    select_capabilities,
    validate_capability_changes,
)
from app.services.context import ContextSection, TaskContextAssembler
from app.services.design import (
    active_provider,
    graph_snapshot,
    latest_technology,
)
from app.services.implementation import (
    assess_command_risks,
    assess_dependency_boundary,
    build_dependency_baseline,
    classify_command,
    command_hash,
    extract_dependency_baseline,
    historical_boundary_owners,
    normalize_validation_commands,
    refresh_batch_status,
    refresh_dependent_jobs,
    run_command,
)
from app.services.interface_contracts import (
    integration_readiness,
    latest_interface_document,
    rebuild_interface_document,
    record_project_action_deferred_interface,
    resolve_interfaces_after_integration,
)
from app.services.llm import OpenAICompatibleClient
from app.services.project_contracts import (
    build_contract_snapshot,
    ensure_project_contract,
    is_contract_path,
    project_validation_commands,
    repair_contract_violations,
    revalidate_contracts,
    validate_contract_snapshot,
    validate_local_references,
    validate_scoped_contract_files,
)
from app.services.prompts import (
    PRODUCT_DESIGNER,
    PROJECT_ACTION_PLAN_CORRECTION_PROMPT,
    PROJECT_ACTION_PROMPT,
    PROJECT_ACTION_REPAIR_PROMPT,
    PROJECT_ACTION_SOLUTION_OPTIONS_PROMPT,
)
from app.services.repository_diagnostics import (
    build_repository_diagnostic_bundle,
    detect_repair_cycle,
    failure_fingerprint,
    parse_failure_diagnostics,
    parse_failure_diagnostics_llm,
    patch_fingerprint,
    repair_progress,
    validate_plan_against_evidence,
)
from app.services.file_editor import FileEditor
from app.services.workspace import (
    GitWorktreeTransaction,
    configure_git_identity,
    ensure_default_gitignore,
    ensure_within,
    git_head_exists,
    git_status,
    remove_transient_system_files,
    run_git,
    scan_repository,
)

ACTION_CATALOG = {
    "readme": ("README 文档", "根据当前项目完整重建根目录 README.md"),
    "documentation": ("项目文档", "生成或更新 doc/ 下的架构、设计、实现、接口和开发文档"),
    "health_check": ("项目健康检查", "检查项目结构、质量、测试与维护风险并生成报告"),
    "quality": ("测试与代码质量", "完善测试、Lint、格式化及代码质量配置"),
    "dependency_audit": ("依赖审计", "审计依赖、锁文件与已知结构问题并生成必要修复"),
    "environment_provisioning": (
        "全局环境准备",
        "统一、串行地安装依赖/软件包并维护项目全局环境，避免各组件各自改动全局环境",
    ),
    "ci_cd": ("CI/CD", "生成或更新持续集成与交付配置"),
    "release": ("发布准备", "准备变更日志、发布清单和版本检查"),
    "license_security": ("许可证与安全", "生成或更新许可证、安全规范和 SECURITY.md"),
    "contract_repair": (
        "项目契约修复",
        "维护共享接口边界；未实现提供方只创建可编译契约桩，不实现其私有组件",
    ),
    "integration_test": (
        "项目联调测试",
        "在全部组件完成后执行完整构建、测试、接口一致性与端到端验证",
    ),
    "git_workspace": (
        "Git 工作区清理",
        "清理系统临时文件、补全默认忽略规则，并自动提交当前未提交更改",
    ),
    "custom": ("自定义项目任务", "按自然语言要求执行跨模块项目级维护或重构"),
}
DOCUMENT_ACTIONS = {"readme", "documentation", "health_check"}
running_project_actions: dict[str, asyncio.Task] = {}
project_action_locks: dict[str, asyncio.Lock] = {}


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
            result[path.relative_to(root).as_posix()] = path.read_text(errors="replace")
    return result


def git_workspace_maintenance_plan() -> ProjectActionPlan:
    return ProjectActionPlan(
        title="清理 Git 工作区",
        summary=(
            "移除 macOS 系统临时文件，补齐 AutoDemand 默认忽略规则，"
            "并在存在未提交更改时自动创建一次维护提交。"
        ),
        files=[],
        validation={"mode": "project_maintenance", "commands": []},
        impact_analysis={
            "documentation_only": True,
            "affected": [],
            "git_workspace": True,
        },
        diagnosis={
            "kind": "git_workspace_maintenance",
            "operations": [
                "remove_transient_system_files",
                "ensure_default_gitignore",
                "auto_commit_dirty_worktree",
            ],
        },
    )


def base_project_action_instruction(instruction: str) -> str:
    value = instruction.strip()
    for marker in (
        "\n\n此前失败：",
        "\n此前失败：",
        "\n\n用户最新确认的修复方向：",
    ):
        value = value.partition(marker)[0].strip()
    return value


def validate_project_action_plan(
    plan: ProjectActionPlan,
    *,
    db: Session | None = None,
    project: Project | None = None,
    action_type: str = "",
    allow_contract_drift: bool = False,
    evidence: dict[str, Any] | None = None,
) -> None:
    seen: set[str] = set()
    for operation in plan.files:
        action = operation.get("action")
        raw_path = str(operation.get("path") or "").strip()
        path = Path(raw_path)
        if action not in {"create", "update", "delete"}:
            raise ValueError("项目任务文件操作只允许 create、update 或 delete")
        if not raw_path or path.is_absolute() or ".." in path.parts or path.parts[0] == ".git":
            raise ValueError(f"无效的项目任务文件路径：{raw_path}")
        if raw_path in seen:
            raise ValueError(f"项目任务包含重复文件：{raw_path}")
        if action != "delete" and not isinstance(operation.get("content"), str):
            raise ValueError(f"文件操作必须包含完整内容：{raw_path}")
        seen.add(raw_path)
    expected_mode = (
        "project_integration" if action_type == "integration_test" else "project_maintenance"
    )
    if plan.validation.mode != expected_mode:
        raise ValueError(
            f"{action_type or '项目维护'} 的 validation.mode 必须是 {expected_mode}"
        )
    normalize_validation_commands(plan)
    for item in plan.validation.commands:
        risk, reason = classify_command(item.command)
        if risk == "forbidden":
            raise ValueError(reason)
    if db and project:
        if action_type == "integration_test":
            unresolved_ids = {
                str(item.get("interface_id"))
                for item in latest_interface_document(db, project).get(
                    "deferred_interfaces",
                    [],
                )
                if item.get("interface_id")
            }
            resolved_ids = {
                str(item)
                for item in plan.diagnosis.get("resolved_interfaces", [])
            }
            missing = sorted(unresolved_ids - resolved_ids)
            if missing:
                raise ValueError(
                    "联调计划必须在 diagnosis.resolved_interfaces 中明确核对遗留接口："
                    + "、".join(missing)
                )
        if plan.diagnosis.get("kind") == "unimplemented_dependency":
            provider_scope_id = str(plan.diagnosis.get("provider_scope_id") or "")
            interface_id = str(plan.diagnosis.get("interface_id") or "")
            signature = str(plan.diagnosis.get("signature") or "")
            if not provider_scope_id or not interface_id or not signature:
                raise ValueError(
                    "unimplemented_dependency 诊断必须提供 provider_scope_id、"
                    "interface_id 和真实 signature"
                )
            provider_boundaries = [
                boundary
                for boundary, owner_scope_id in historical_boundary_owners(
                    db,
                    project.id,
                )
                if owner_scope_id == provider_scope_id
            ]
            forbidden = [
                str(item.get("path") or "")
                for item in plan.files
                if not is_contract_path(str(item.get("path") or ""))
                and any(
                    str(item.get("path") or "") == boundary
                    or str(item.get("path") or "").startswith(f"{boundary}/")
                    for boundary in provider_boundaries
                )
            ]
            if forbidden:
                raise ValueError(
                    "未实现依赖任务禁止修改提供方私有组件："
                    + "、".join(forbidden)
                )
        validate_capability_changes(
            db,
            project.id,
            plan.capability_changes,
            action_type=action_type,
            allow_contract_drift=allow_contract_drift,
        )
    if evidence:
        problems = validate_plan_against_evidence(plan.model_dump(), evidence)
        if problems:
            raise ValueError("\n".join(problems))


def with_mandatory_validation(
    plan: ProjectActionPlan,
    root: Path,
) -> ProjectActionPlan:
    if plan.validation.mode != "project_integration":
        return plan
    existing = {item.command for item in plan.validation.commands}
    commands = list(plan.validation.commands)
    for command in project_validation_commands(root):
        if command not in existing:
            commands.append(
                ValidationCommand(
                    command=command,
                    purpose="完整项目联调验证",
                    paths=["."],
                    interface_ids=[],
                )
            )
    return plan.model_copy(
        update={"validation": plan.validation.model_copy(update={"commands": commands})}
    )


def repair_strategy(bundle: dict[str, Any], repeated: bool) -> str:
    kinds = [item.get("kind") for item in bundle.get("diagnostics", []) if item.get("kind")]
    primary = kinds[0] if kinds else "compile_error"
    strategies = {
        "duplicate_definition": "select_canonical_definition",
        "missing_symbol": "reuse_compatible_symbol_before_create",
        "interface_mismatch": "derive_signature_from_contract_and_consumers",
        "module_reference": "repair_from_manifest_and_source_layout",
        "environment": "separate_environment_failure",
        "compile_error": "trace_symbol_reference_closure",
    }
    strategy = strategies.get(primary, "trace_symbol_reference_closure")
    return f"{strategy}_expanded" if repeated else strategy


async def correct_project_action_plan(
    client: OpenAICompatibleClient,
    plan: ProjectActionPlan,
    validation_error: ValueError,
    task_context: str,
    *,
    db: Session | None = None,
    project: Project | None = None,
    action_type: str = "",
    allow_contract_drift: bool = False,
    evidence: dict[str, Any] | None = None,
) -> ProjectActionPlan:
    corrected = await client.complete_json(
        system=PRODUCT_DESIGNER.format(language=ui_language_name()),
        prompt=PROJECT_ACTION_PLAN_CORRECTION_PROMPT.format(
            task_context=task_context,
            plan=json.dumps(plan.model_dump(), ensure_ascii=False),
            validation_error=str(validation_error),
            language=ui_language_name(),
        ),
        schema=ProjectActionPlan,
    )
    validate_project_action_plan(
        corrected,
        db=db,
        project=project,
        action_type=action_type,
        allow_contract_drift=allow_contract_drift,
        evidence=evidence,
    )
    return corrected


async def generate_project_action_plan(
    db: Session,
    project: Project,
    action_type: str,
    instruction: str,
    license_type: str | None = None,
) -> ProjectActionPlan:
    if action_type not in ACTION_CATALOG:
        raise ValueError("未知的项目功能类型")
    if action_type == "git_workspace":
        return git_workspace_maintenance_plan()
    if action_type == "custom" and not instruction.strip():
        raise ValueError("自定义项目任务必须填写具体要求")
    if action_type == "license_security" and not license_type and "许可证类型：" not in instruction:
        raise ValueError("生成许可证前必须选择许可证类型")
    if action_type == "integration_test":
        readiness = integration_readiness(db, project)
        if not readiness["ready"]:
            raise ValueError("项目尚未满足联调条件：" + "；".join(readiness["blockers"]))
    provider = active_provider(db)
    client = OpenAICompatibleClient(provider)
    task_instruction = instruction.strip() or ACTION_CATALOG[action_type][1]
    capabilities = await select_capabilities(
        db,
        project.id,
        json.dumps(
            {
                "operation": "project_action",
                "action_type": action_type,
                "instruction": task_instruction,
            },
            ensure_ascii=False,
        ),
        client=client,
    )
    dependency_baseline = await extract_dependency_baseline(
        db, project, Path(project.path), client
    )
    task_context = await TaskContextAssembler(
        db,
        project,
        provider,
        client=client,
    ).assemble(
        task=f"项目任务：{action_type}",
        fixed_prompt_tokens=6000,
        sections=[
            ContextSection(
                "design",
                "项目设计树",
                project_snapshot(db, project),
                ["design-scopes"],
                90,
            ),
            ContextSection(
                "design",
                "技术路线",
                latest_technology(db, project.id),
                ["technology-route"],
                70,
            ),
            ContextSection(
                "interface_document",
                "机器接口清单",
                latest_interface_document(db, project),
                ["doc/ai-interface-contracts.json"],
                100,
            ),
            ContextSection(
                "interface_document",
                "项目契约",
                ensure_project_contract(db, project).snapshot,
                ["project-contract"],
                95,
            ),
            ContextSection(
                "repository",
                "相关仓库结构",
                scan_repository(Path(project.path), max_files=500),
                ["repository"],
                85,
            ),
            ContextSection(
                "design",
                "共享能力",
                capabilities,
                ["shared-capabilities"],
                60,
            ),
            ContextSection(
                "repository",
                "依赖基线",
                dependency_baseline,
                ["dependency-baseline"],
                80,
            ),
            ContextSection(
                "design",
                "已有项目文档",
                existing_documents(project),
                ["README.md", "doc/"],
                40,
            ),
        ],
    )
    plan = await client.complete_json(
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
            instruction=task_instruction,
            design=task_context,
            technology="已包含在项目设计树上下文中。",
            shared="已包含在项目设计树上下文中。",
            contract="已包含在项目设计树上下文中。",
            repository="已包含在项目设计树上下文中。",
            documents="已包含在项目设计树上下文中。",
            license_type=license_type or "未选择",
            language=ui_language_name(),
        ),
        schema=ProjectActionPlan,
    )
    try:
        validate_project_action_plan(
            plan,
            db=db,
            project=project,
            action_type=action_type,
        )
    except ValueError as exc:
        plan = await correct_project_action_plan(
            client,
            plan,
            exc,
            json.dumps(
                {
                    "action_type": action_type,
                    "instruction": task_instruction,
                    "project": project.name,
                },
                ensure_ascii=False,
            ),
            db=db,
            project=project,
            action_type=action_type,
        )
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
    await event_bus.publish({"type": "project-actions.updated", "project_id": project_id})


def upgraded_implementation_id(job: Job) -> str | None:
    result = job.result if isinstance(job.result, dict) else {}
    value = result.get("upgraded_from_implementation_id")
    return str(value) if value else None


def is_upgraded_project_action(db: Session, run: ProjectActionRun) -> bool:
    job = db.get(Job, run.job_id) if run.job_id else None
    return bool(job and upgraded_implementation_id(job))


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
        scope.implemented_revision = original.design_revision
        if scope.revision != scope.implemented_revision:
            scope.implementation_status = "changes_pending"
        else:
            scope.implementation_status = "up_to_date"
    original_job = db.get(Job, original.job_id) if original.job_id else None
    if original_job:
        original_job.status = JobStatus.completed
        original_job.progress = 100
        original_job.error = None
        if scope and scope.implementation_status == "changes_pending":
            original_job.message = (
                "升级后的项目任务已完成，但设计有更新，可能需要增量实现"
            )
        else:
            original_job.message = "升级后的项目任务已完成，原组件任务已满足"
        result = original_job.result if isinstance(original_job.result, dict) else {}
        original_job.result = result | {
            "commit_sha": sha,
            "branch": branch,
            "upgraded_project_action_id": project_job.result.get("project_action_id"),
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
    statuses = (
        [JobStatus.running]
        if is_upgraded_project_action(db, run)
        else [JobStatus.queued, JobStatus.running]
    )
    return (
        db.scalar(
            select(ImplementationRun.id).where(
                ImplementationRun.project_id == run.project_id,
                ImplementationRun.created_at <= run.created_at,
                ImplementationRun.status.in_(statuses),
            )
        )
        is not None
    )


def current_git_branch(root: Path) -> str | None:
    branch = run_git(root, "branch", "--show-current", check=False).stdout.strip()
    return branch or None


def execute_git_workspace_maintenance(
    project: Project,
    instruction: str = "",
) -> dict[str, Any]:
    root = Path(project.path).expanduser().resolve()
    if not root.exists():
        raise ValueError("项目目录不存在，无法清理 Git 工作区")
    if not (root / ".git").exists():
        run_git(root, "init")
    configure_git_identity(root)
    if not git_head_exists(root) and not current_git_branch(root):
        run_git(root, "symbolic-ref", "HEAD", f"refs/heads/autodemand/{project.slug}")

    before = git_status(root)
    removed_files = remove_transient_system_files(root)
    gitignore_updated = ensure_default_gitignore(root)
    run_git(root, "add", "--all")
    staged = run_git(root, "diff", "--cached", "--quiet", check=False)
    committed = staged.returncode != 0
    commit_message = "chore: clean git workspace"
    if instruction.strip():
        commit_message = f"{commit_message}\n\n{instruction.strip()[:1000]}"
    if committed:
        run_git(root, "commit", "-m", commit_message)
    elif not git_head_exists(root):
        run_git(root, "commit", "--allow-empty", "-m", "chore: initialize git workspace")
        committed = True

    after = git_status(root)
    if after["dirty"]:
        raise RuntimeError("Git 工作区清理后仍不干净：\n" + str(after.get("changes") or ""))
    sha = run_git(root, "rev-parse", "HEAD", check=False).stdout.strip()
    return {
        "commit_sha": sha or None,
        "branch": after.get("branch") or current_git_branch(root),
        "committed": committed,
        "removed_files": removed_files,
        "gitignore_updated": gitignore_updated,
        "before": before,
        "after": after,
    }


def resume_queued_project_actions() -> None:
    with SessionLocal() as db:
        recoverable = list(
            db.scalars(
                select(ProjectActionRun).where(
                    ProjectActionRun.status == JobStatus.interrupted,
                    ProjectActionRun.stage.in_(["waiting_solution", "failed"]),
                )
            ).all()
        )
        for run in recoverable:
            state = dict(run.repair_state or {})
            restart_failure = (run.last_failure or {}).get("exception_type") == "ApplicationRestart"
            if state.get("blocker") and not (
                restart_failure and state.get("blocker") == "internal_error"
            ):
                continue
            prior_solutions = int(state.get("solution_count") or 0)
            if not prior_solutions:
                prior_solutions = (
                    db.scalar(
                        select(func.count(ActionRequest.id)).where(
                            ActionRequest.action_type == "project_action_solution",
                            ActionRequest.target_id == run.id,
                            ActionRequest.status == "succeeded",
                        )
                    )
                    or 0
                )
            if prior_solutions < 1 and not restart_failure:
                continue
            kinds = {item.get("kind") for item in parse_failure_diagnostics(run.last_failure or {})}
            if "environment" in kinds:
                continue
            run.status = JobStatus.queued
            run.stage = "queued"
            run.solution_options = []
            run.instruction = base_project_action_instruction(run.instruction)
            run.source_fingerprint = "stale-recovery"
            state.pop("blocker", None)
            state.pop("internal_error", None)
            run.repair_state = state
            job = db.get(Job, run.job_id) if run.job_id else None
            if job:
                job.status = JobStatus.queued
                job.error = None
                job.message = "检测到可确定修复的源码错误，已恢复自动诊断"
        db.commit()
        run_ids = list(
            db.scalars(
                select(ProjectActionRun.id).where(
                    ProjectActionRun.status == JobStatus.queued,
                    ProjectActionRun.stage != "draft",
                )
            ).all()
        )
    for run_id in run_ids:
        launch_project_action(run_id)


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


async def assemble_project_action_recovery_context(
    db: Session,
    project: Project,
    provider: Any,
    client: OpenAICompatibleClient,
    *,
    task: str,
    run: ProjectActionRun,
    repository_root: Path,
    failure: dict[str, Any],
    evidence: dict[str, Any] | None = None,
) -> str:
    return await TaskContextAssembler(
        db,
        project,
        provider,
        client=client,
    ).assemble(
        task=task,
        fixed_prompt_tokens=6000,
        sections=[
            ContextSection(
                "repository",
                "相关仓库结构",
                scan_repository(repository_root, max_files=700),
                [str(repository_root)],
                90,
            ),
            ContextSection(
                "interface_document",
                "机器接口清单",
                latest_interface_document(db, project),
                ["doc/ai-interface-contracts.json"],
                100,
            ),
            ContextSection(
                "code",
                "当前项目任务计划",
                run.plan,
                [f"project-action:{run.id}"],
                100,
            ),
            ContextSection(
                "test_output",
                "当前失败",
                failure,
                [f"project-action:{run.id}:failure"],
                100,
            ),
            ContextSection(
                "repair_history",
                "项目修复状态",
                {
                    "repair_state": run.repair_state,
                    "repair_attempts": run.repair_attempts,
                },
                [f"project-action:{run.id}:repairs"],
                75,
            ),
            ContextSection(
                "code",
                "结构化诊断证据",
                evidence or {},
                [f"project-action:{run.id}:evidence"],
                95,
            ),
        ],
    )


async def repair_project_action_plan(
    db: Session,
    project: Project,
    run: ProjectActionRun,
    plan: ProjectActionPlan,
    failure: dict[str, Any],
    worktree: Path,
    evidence: dict[str, Any],
    strategy: str,
    forbidden_fingerprints: list[str],
) -> ProjectActionPlan:
    provider = active_provider(db)
    client = OpenAICompatibleClient(provider)
    context = await assemble_project_action_recovery_context(
        db,
        project,
        provider,
        client,
        task="修复项目任务失败",
        run=run,
        repository_root=worktree,
        failure=failure,
        evidence=evidence,
    )
    repaired = await client.complete_json(
        system=PRODUCT_DESIGNER.format(language=ui_language_name()),
        prompt=PROJECT_ACTION_REPAIR_PROMPT.format(
            plan=context,
            repository="已包含在任务上下文中。",
            failure="已包含在任务上下文中。",
            repair_round=run.repair_attempts + 1,
            evidence="已包含在任务上下文中。",
            strategy=strategy,
            forbidden_fingerprints=json.dumps(forbidden_fingerprints),
            language=ui_language_name(),
        ),
        schema=ProjectActionPlan,
    )
    try:
        validate_project_action_plan(
            repaired,
            db=db,
            project=project,
            action_type=run.action_type,
            allow_contract_drift=is_upgraded_project_action(db, run)
            or bool(repaired.diagnosis.get("shared_contract_drift")),
            evidence=evidence,
        )
    except ValueError as exc:
        repaired = await correct_project_action_plan(
            client,
            repaired,
            exc,
            json.dumps(
                {
                    "action_type": run.action_type,
                    "instruction": run.instruction,
                    "repair_round": run.repair_attempts + 1,
                    "failure": failure,
                },
                ensure_ascii=False,
            ),
            db=db,
            project=project,
            action_type=run.action_type,
            allow_contract_drift=is_upgraded_project_action(db, run)
            or bool(repaired.diagnosis.get("shared_contract_drift")),
            evidence=evidence,
        )
    return repaired


async def generate_project_action_solution_options(
    db: Session,
    project: Project,
    run: ProjectActionRun,
    failure: dict[str, Any],
) -> ImplementationSolutionOptions:
    provider = active_provider(db)
    client = OpenAICompatibleClient(provider)
    context = await assemble_project_action_recovery_context(
        db,
        project,
        provider,
        client,
        task="生成项目任务失败后续方案",
        run=run,
        repository_root=Path(project.path),
        failure=failure,
    )
    return await client.complete_json(
        system=PRODUCT_DESIGNER.format(language=ui_language_name()),
        prompt=PROJECT_ACTION_SOLUTION_OPTIONS_PROMPT.format(
            action_type=run.action_type,
            instruction=run.instruction,
            plan=context,
            failure="已包含在任务上下文中。",
            repository="已包含在任务上下文中。",
            contract="已包含在任务上下文的机器接口清单中。",
            language=ui_language_name(),
        ),
        schema=ImplementationSolutionOptions,
    )


def fallback_project_action_solution_options(
    failure: dict[str, Any],
) -> ImplementationSolutionOptions:
    detail = str(failure.get("output") or failure.get("message") or "项目任务自动修复未能完成")
    return ImplementationSolutionOptions(
        summary="项目任务无法继续自动修复，请选择后续方案或输入自己的方案。",
        options=[
            {
                "id": "repair_project_files",
                "title": "重新诊断项目文件与接口",
                "description": "基于当前 HEAD 重新扫描跨模块代码和契约，生成新的完整修复计划。",
                "rationale": detail,
                "tradeoffs": ["可能扩大文件修改范围"],
                "action": "directed_repair",
                "instruction": "重新扫描当前仓库，修复真实代码、接口和契约问题后执行完整验证。",
            },
            {
                "id": "adapt_existing_environment",
                "title": "适配当前已有环境",
                "description": "不安装系统工具，调整依赖恢复和验证方式以使用现有环境。",
                "rationale": detail,
                "tradeoffs": ["部分联网验证可能改为本地可验证范围"],
                "action": "directed_repair",
                "instruction": "仅使用当前已安装工具和本地缓存，调整项目计划并清晰记录验证限制。",
            },
        ],
    )


async def execute_project_action(run_id: str) -> None:
    with SessionLocal() as db:
        run = db.get(ProjectActionRun, run_id)
        if not run:
            return
        project_id = run.project_id
    lock = project_action_locks.setdefault(project_id, asyncio.Lock())
    async with lock:
        await _execute_project_action_locked(run_id)


async def _execute_project_action_locked(run_id: str) -> None:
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
            if run.action_type == "git_workspace":
                run.stage = "cleaning"
                job.progress = 35
                job.message = "正在清理 Git 工作区并提交未提交更改"
                db.commit()
                await publish_project_action(job, project.id)
                result = execute_git_workspace_maintenance(project, run.instruction)
                run.status = JobStatus.completed
                run.stage = "completed"
                run.commit_sha = str(result.get("commit_sha") or "")
                run.branch = str(result.get("branch") or "")
                run.impact_analysis = plan.impact_analysis
                run.last_failure = None
                run.solution_options = []
                run.selected_solution = None
                ensure_project_contract(db, project)
                job.status = JobStatus.completed
                job.progress = 100
                job.message = "Git 工作区已清理"
                job.result = {
                    "project_action_id": run.id,
                    "commit_sha": run.commit_sha,
                    "branch": run.branch,
                    "committed": bool(result.get("committed")),
                    "removed_files": result.get("removed_files") or [],
                    "gitignore_updated": bool(result.get("gitignore_updated")),
                    "before": result.get("before") or {},
                    "after": result.get("after") or {},
                }
                db.commit()
                await publish_project_action(job, project.id)
                # 清理完成后，自动重试被脏工作区阻塞的实现任务
                failed_runs = list(
                    db.scalars(
                        select(ImplementationRun).where(
                            ImplementationRun.project_id == project.id,
                            ImplementationRun.status == JobStatus.failed,
                            ImplementationRun.stage == "failed",
                        )
                    ).all()
                )
                for failed_run in failed_runs:
                    failed_job = db.get(Job, failed_run.job_id) if failed_run.job_id else None
                    result_data = failed_job.result if failed_job and isinstance(failed_job.result, dict) else {}
                    if result_data.get("preflight") in {"dirty_worktree", "dirty_worktree_auto_committed"}:
                        failed_run.status = JobStatus.queued
                        failed_run.stage = "queued"
                        if failed_job:
                            failed_job.status = JobStatus.queued
                            failed_job.message = "Git 工作区已清理，任务自动恢复"
                            failed_job.error = None
                db.commit()
                from app.routers.implementations import launch
                launch()
                return
            current_fingerprint = source_fingerprint(project)
            if run.source_fingerprint and run.source_fingerprint != current_fingerprint:
                job.message = "仓库已变化，正在基于当前 HEAD 重新生成项目计划"
                db.commit()
                await publish_project_action(job, project.id)
                plan = await generate_project_action_plan(
                    db,
                    project,
                    run.action_type,
                    base_project_action_instruction(run.instruction),
                )
                run.instruction = base_project_action_instruction(run.instruction)
                run.plan = plan.model_dump()
                run.source_fingerprint = current_fingerprint
                run.impact_analysis = plan.impact_analysis
                db.commit()
            excluded = set(run.excluded_files or [])
            while True:
                transaction = GitWorktreeTransaction(
                    Path(project.path), project.slug, f"project-action-{run.id}"
                )
                try:
                    transaction.provider_config = active_provider(db)
                except Exception:
                    pass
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
                rebuild_interface_document(
                    db,
                    project,
                    root=worktree,
                    persist_revision=False,
                )
                failure: dict[str, Any] | None = None
                execution_plan = with_mandatory_validation(plan, worktree)
                # dependency_audit 与 environment_provisioning 是被授权统一维护项目
                # 全局环境（依赖清单/锁文件/包管理器配置）的任务，豁免依赖边界检查，
                # 否则全局环境准备任务自身会被拦截，形成死循环。
                if run.action_type not in {"dependency_audit", "environment_provisioning"}:
                    provider = active_provider(db)
                    client = OpenAICompatibleClient(provider)
                    dependency_boundary = await assess_dependency_boundary(
                        execution_plan,
                        worktree,
                        None,
                        client,
                    )
                    if dependency_boundary.crosses_boundary:
                        boundary_list = "、".join(dependency_boundary.boundary_files)
                        failure = {
                            "exit_code": 126,
                            "output": (
                                "项目计划跨越了依赖边界，涉及文件："
                                + (boundary_list or "无具体文件列表")
                                + "。原因："
                                + dependency_boundary.reason
                                + "。建议升级为依赖审计（dependency_audit）项目级任务。"
                            ),
                            "exception_type": "DependencyBoundaryViolation",
                            "message": "项目计划修改了依赖清单、锁文件或包管理器配置",
                            "command_index": 0,
                            "command_count": len(execution_plan.validation.commands),
                        }
                try:
                    validate_project_action_plan(
                        execution_plan,
                        db=db,
                        project=project,
                        action_type=run.action_type,
                        allow_contract_drift=is_upgraded_project_action(db, run)
                        or bool(execution_plan.diagnosis.get("shared_contract_drift")),
                    )
                except ValueError as exc:
                    failure = {
                        "exit_code": 126,
                        "output": str(exc),
                        "exception_type": "PlanEvidenceViolation",
                        "message": "项目修复计划未通过证据与契约校验",
                        "command_index": 0,
                        "command_count": len(execution_plan.validation.commands),
                    }
                changed_paths = {
                    str(item.get("path") or "")
                    for item in execution_plan.files
                    if item.get("path")
                }
                contract_problems = (
                    [
                        *validate_contract_snapshot(
                            worktree,
                            build_contract_snapshot(worktree),
                        ),
                        *validate_local_references(worktree),
                    ]
                    if execution_plan.validation.mode == "project_integration"
                    else [
                        *validate_scoped_contract_files(worktree, changed_paths),
                        *validate_local_references(worktree, changed_paths),
                    ]
                )
                if contract_problems and not failure:
                    failure = {
                        "exit_code": 126,
                        "output": "\n".join(contract_problems),
                        "exception_type": "ContractViolation",
                        "message": "项目级变更造成模块、接口或本地引用契约不一致",
                        "contract_problems": contract_problems,
                    }
                run.stage = "validation"
                job.progress = 55
                job.message = "正在验证项目级变更"
                db.commit()
                await publish_project_action(job, project.id)
                command_count = len(execution_plan.validation.commands)
                for command_index, validation_command in enumerate(
                    execution_plan.validation.commands if not failure else [],
                    start=1,
                ):
                    command = validation_command.command
                    job.message = (
                        f"正在执行项目命令 {command_index}/{command_count}：{command[:160]}"
                    )
                    db.commit()
                    await publish_project_action(job, project.id)
                    risk, reason = classify_command(command)
                    if risk == "forbidden":
                        failure = {
                            "failed_command": command,
                            "command_index": command_index,
                            "command_count": command_count,
                            "exception_type": "ForbiddenCommand",
                            "message": reason,
                        }
                        break
                    if risk == "approval_required":
                        if run.auto_command_review:
                            decision = (await assess_command_risks(db, project, [command]))[0]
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
                            previous_result = job.result if isinstance(job.result, dict) else {}
                            job.result = previous_result | {"project_action_id": run.id}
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
                        approval.status = "executed" if result.get("exit_code") == 0 else "failed"
                        approval.executed_at = datetime.now(UTC)
                        approval.exit_code = result.get("exit_code")
                        approval.execution_output = str(result.get("output") or "")
                    if result.get("exit_code") != 0:
                        failure = result | {
                            "failed_command": command,
                            "command_index": command_index,
                            "command_count": command_count,
                        }
                        break
                if not failure:
                    latest_round = db.scalar(
                        select(ProjectActionRepairRound)
                        .where(ProjectActionRepairRound.project_action_id == run.id)
                        .order_by(ProjectActionRepairRound.round_number.desc())
                    )
                    if latest_round and latest_round.status == "generated":
                        latest_round.progress = True
                        latest_round.status = "validated"
                        latest_round.validation_result = {
                            "success": True,
                            "commands": [
                                item.command for item in execution_plan.validation.commands
                            ],
                        }
                    break
                run.last_failure = failure
                signature = failure_fingerprint(failure)

                # ── ContractViolation 自愈 ──
                if failure.get("exception_type") == "ContractViolation":
                    contract_issues = failure.get("contract_problems") or []
                    if contract_issues and run.repair_attempts < run.max_repairs:
                        client = OpenAICompatibleClient(active_provider(db))
                        repair_files = await repair_contract_violations(
                            db, project, worktree, contract_issues, client
                        )
                        if repair_files:
                            # 写入当前 worktree 并追加到 plan.files 以便新 worktree 也能写入
                            editor = FileEditor(Path(project.path), worktree)
                            editor.apply(repair_files)
                            for rf in repair_files:
                                if not any(
                                    str(f.get("path") or "") == rf["path"]
                                    for f in plan.files
                                ):
                                    plan.files.append(rf)
                            remaining = revalidate_contracts(
                                worktree,
                                changed_paths,
                                execution_plan.validation.mode,
                            )
                            if not remaining:
                                failure = {}
                                run.repair_attempts += 1
                                continue
                            failure["output"] = "\n".join(remaining)
                            failure["contract_problems"] = remaining

                previous_rounds = list(
                    db.scalars(
                        select(ProjectActionRepairRound)
                        .where(ProjectActionRepairRound.project_action_id == run.id)
                        .order_by(ProjectActionRepairRound.round_number)
                    ).all()
                )
                previous = previous_rounds[-1] if previous_rounds else None
                repeated = bool(previous and previous.failure_signature == signature)
                progress_result = (
                    repair_progress(previous.evidence, failure)
                    if previous and previous.status == "generated"
                    else None
                )
                if previous and previous.status == "generated":
                    previous.progress = bool(progress_result and progress_result["progressed"])
                    previous.status = "failed"
                    previous.validation_result = {
                        "success": False,
                        "failure": failure,
                        "failure_signature": signature,
                        "changed": not repeated,
                        "progress": progress_result,
                    }
                if not run.repair_started_at:
                    run.repair_started_at = datetime.now(UTC)
                repair_started_at = run.repair_started_at
                if repair_started_at.tzinfo is None:
                    repair_started_at = repair_started_at.replace(tzinfo=UTC)
                elapsed = datetime.now(UTC) - repair_started_at
                expansion_level = min(
                    2,
                    sum(1 for item in previous_rounds if item.failure_signature == signature),
                )
                evidence = build_repository_diagnostic_bundle(
                    db,
                    project.id,
                    worktree,
                    failure,
                    expansion_level=expansion_level,
                )
                evidence["command_index"] = int(failure.get("command_index") or 0)
                try:
                    repository_context = {
                        "project_name": project.name,
                        "project_goal": project.goal,
                        "worktree": str(worktree),
                    }
                    repair_history = [
                        {
                            "round": item.round_number,
                            "fingerprint": item.failure_signature,
                            "patch_fingerprint": item.patch_fingerprint,
                            "progress": item.progress,
                            "diagnostic_kind": (item.validation_result or {}).get("diagnostic_kind", ""),
                        }
                        for item in previous_rounds[-5:]
                    ]
                    client = OpenAICompatibleClient(active_provider(db))
                    llm_diagnosis = await parse_failure_diagnostics_llm(
                        failure, repository_context, repair_history, client
                    )
                    evidence["llm_diagnosis"] = llm_diagnosis
                except Exception:
                    evidence["llm_diagnosis"] = {
                        "error": "LLM 诊断调用失败",
                        "regex_diagnostics": evidence.get("diagnostics", []),
                        "llm_diagnosis": {
                            "category": "unknown",
                            "compatibility_details": "none",
                            "suggested_fix_direction": "",
                            "needs_dependency_audit": False,
                            "confidence": "low",
                            "reasoning": "LLM 诊断调用异常。",
                        },
                    }
                strategy = repair_strategy(evidence, repeated)
                previous_state = dict(run.repair_state or {})
                no_progress_count = int(previous_state.get("no_progress_count") or 0)
                if progress_result:
                    no_progress_count = (
                        0 if progress_result["progressed"] else no_progress_count + 1
                    )
                # LLM 驱动的循环检测：捕获 fingerprint 无法检测的语义等价循环
                cycle_detection: dict[str, Any] = {
                    "is_futile_cycle": False,
                    "cycle_type": "none",
                    "cycle_description": "",
                    "suggested_exit_action": "continue_repair",
                    "confidence": "low",
                }
                if len(previous_rounds) >= 2:
                    try:
                        dep_baseline = build_dependency_baseline(worktree)
                        repair_history_for_cycle = []
                        for item in previous_rounds[-5:]:
                            round_evidence = (item.evidence or {})
                            round_validation = (item.validation_result or {})
                            repair_history_for_cycle.append({
                                "round": item.round_number,
                                "fingerprint": item.failure_signature,
                                "patch_fingerprint": item.patch_fingerprint,
                                "progress": item.progress,
                                "diagnostic_kind": round_validation.get("diagnostic_kind", ""),
                                "llm_diagnosis": round_evidence.get("llm_diagnosis"),
                                "failure": round_validation.get("failure", {}),
                            })
                        cycle_detection = await detect_repair_cycle(
                            repair_history=repair_history_for_cycle,
                            dependency_baseline=dep_baseline,
                            client=client,
                        )
                    except Exception:
                        pass
                evidence["cycle_detection"] = cycle_detection
                run.repair_state = {
                    "effective_repairs": run.repair_attempts,
                    "last_failure_signature": signature,
                    "diagnostic_kind": (evidence.get("diagnostics", [{}])[0].get("kind")),
                    "related_symbols": evidence.get("target_symbols", []),
                    "evidence_files": [item.get("path") for item in evidence.get("files", [])[:20]],
                    "strategy": strategy,
                    "progress": (progress_result["progressed"] if progress_result else None),
                    "progress_reason": (progress_result["reason"] if progress_result else ""),
                    "no_progress_count": no_progress_count,
                    "solution_count": int(previous_state.get("solution_count") or 0),
                    "generation_failures": int(previous_state.get("generation_failures") or 0),
                    "expansion_level": expansion_level,
                    "elapsed_seconds": int(elapsed.total_seconds()),
                    "is_futile_cycle": cycle_detection["is_futile_cycle"],
                    "cycle_type": cycle_detection["cycle_type"],
                    "cycle_description": cycle_detection["cycle_description"],
                    "suggested_exit_action": cycle_detection["suggested_exit_action"],
                }
                kinds = {item.get("kind") for item in evidence.get("diagnostics", [])}
                budget_exhausted = no_progress_count >= run.max_repairs
                futile_cycle_stop = (
                    cycle_detection["is_futile_cycle"]
                    and (repeated or not (progress_result and progress_result["progressed"]))
                )
                requires_user = "environment" in kinds or budget_exhausted or futile_cycle_stop
                if requires_user:
                    state = dict(run.repair_state or {})
                    if "environment" in kinds:
                        state["blocker"] = "environment"
                    elif futile_cycle_stop:
                        state["blocker"] = "futile_repair_cycle"
                    else:
                        state["blocker"] = "no_progress_budget"
                    run.repair_state = state
                    try:
                        solutions = await generate_project_action_solution_options(
                            db, project, run, failure
                        )
                    except Exception:
                        solutions = fallback_project_action_solution_options(failure)
                    run.solution_options = solutions.model_dump()["options"]
                    run.selected_solution = None
                    run.status = JobStatus.interrupted
                    run.stage = "waiting_solution"
                    job.status = JobStatus.interrupted
                    job.progress = 70
                    job.error = None
                    if futile_cycle_stop:
                        job.message = "检测到修复陷入无效循环（{}），建议进行依赖审计".format(
                            cycle_detection["cycle_description"][:80]
                        )
                    else:
                        job.message = "项目任务需要选择后续修复方案"
                    previous_result = job.result if isinstance(job.result, dict) else {}
                    job.result = previous_result | {
                        "project_action_id": run.id,
                        "preflight": "project_action_solution_required",
                        "solution_summary": solutions.summary,
                        "cycle_detection": cycle_detection if futile_cycle_stop else None,
                    }
                    db.commit()
                    await publish_project_action(job, project.id)
                    transaction.cleanup()
                    return
                forbidden = [
                    item.patch_fingerprint for item in previous_rounds if item.patch_fingerprint
                ]
                repaired: ProjectActionPlan | None = None
                repair_error: Exception | None = None
                for _ in range(3):
                    try:
                        candidate = await repair_project_action_plan(
                            db,
                            project,
                            run,
                            plan,
                            failure,
                            worktree,
                            evidence,
                            strategy,
                            forbidden,
                        )
                        candidate_fingerprint = patch_fingerprint(candidate.model_dump())
                        if candidate_fingerprint in forbidden:
                            forbidden.append(candidate_fingerprint)
                            raise ValueError("模型返回了已失败的重复补丁")
                        repaired = candidate
                        break
                    except Exception as exc:
                        repair_error = exc
                if not repaired:
                    state = dict(run.repair_state or {})
                    generation_failures = int(state.get("generation_failures") or 0) + 1
                    state["generation_failures"] = generation_failures
                    state["last_generation_error"] = str(repair_error)
                    state["expansion_level"] = min(2, int(state.get("expansion_level") or 0) + 1)
                    run.repair_state = state
                    db.commit()
                    transaction.cleanup()
                    transaction = None
                    if generation_failures < run.max_repairs:
                        job.message = "修复计划未通过证据校验，正在扩大源码范围重新诊断"
                        await publish_project_action(job, project.id)
                        continue
                    try:
                        solutions = await generate_project_action_solution_options(
                            db, project, run, failure
                        )
                    except Exception:
                        solutions = fallback_project_action_solution_options(failure)
                    run.solution_options = solutions.model_dump()["options"]
                    state = dict(run.repair_state or {})
                    state["blocker"] = "evidence_conflict"
                    run.repair_state = state
                    run.status = JobStatus.interrupted
                    run.stage = "waiting_solution"
                    job.status = JobStatus.interrupted
                    job.message = "多次无法生成有证据的不同补丁，需要用户确认冲突"
                    db.commit()
                    await publish_project_action(job, project.id)
                    return
                candidate_fingerprint = patch_fingerprint(repaired.model_dump())
                run.repair_attempts += 1
                run.plan = repaired.model_dump()
                state = dict(run.repair_state or {})
                state["generation_failures"] = 0
                state.pop("blocker", None)
                run.repair_state = state
                db.add(
                    ProjectActionRepairRound(
                        project_action_id=run.id,
                        round_number=run.repair_attempts,
                        diagnosis=repaired.diagnosis,
                        strategy=repaired.repair_strategy or strategy,
                        evidence=evidence,
                        failure_signature=signature,
                        patch_fingerprint=candidate_fingerprint,
                        plan=repaired.model_dump(),
                        progress=False,
                        status="generated",
                    )
                )
                plan = repaired
                job.message = (
                    f"已完成 {run.repair_attempts} 次有效修复；"
                    f"当前策略：{repaired.repair_strategy or strategy}"
                )
                db.commit()
                await publish_project_action(job, project.id)
                transaction.cleanup()
                transaction = None
            run.stage = "integration"
            job.progress = 85
            job.message = "正在集成项目级变更"
            db.commit()
            previous_sha = run_git(Path(project.path), "rev-parse", "HEAD").stdout.strip()
            record_project_action_deferred_interface(
                db,
                project,
                run,
                plan.diagnosis,
            )
            if run.action_type == "integration_test":
                resolve_interfaces_after_integration(
                    db,
                    project,
                    [
                        str(item)
                        for item in plan.diagnosis.get("resolved_interfaces", [])
                    ],
                )
            rebuild_interface_document(
                db,
                project,
                root=worktree,
                persist_revision=False,
            )
            db.flush()
            try:
                sha, branch = await transaction.commit_and_integrate(
                    f"chore: {plan.title[:60]}"
                )
            except Exception:
                db.rollback()
                raise
            try:
                revisions = apply_capability_changes(
                    db,
                    run,
                    plan.capability_changes,
                    sha,
                )
                changed_keys = {
                    str(snapshot.get("stable_key"))
                    for revision in revisions
                    for snapshot in (revision.after, revision.before)
                    if snapshot and snapshot.get("stable_key")
                }
                reconciled = reconcile_capabilities_from_repository(
                    db,
                    project.id,
                    Path(project.path),
                    changed_keys,
                )
                reconciled_by_id = {item.id: item for item in reconciled}
                for revision in revisions:
                    capability = reconciled_by_id.get(revision.capability_id)
                    if capability:
                        revision.after = capability_snapshot(capability)
                if changed_keys:
                    referenced_nodes = list(
                        db.scalars(
                            select(DesignNode)
                            .join(
                                DesignScope,
                                DesignNode.scope_id == DesignScope.id,
                            )
                            .where(DesignScope.project_id == project.id)
                        ).all()
                    )
                    for node in referenced_nodes:
                        refs = set((node.details or {}).get("capability_refs", []))
                        if not refs.intersection(changed_keys):
                            continue
                        scope = db.get(DesignScope, node.scope_id)
                        if scope:
                            scope.implementation_status = "changes_pending"
                            if scope.status == DesignStatus.implemented:
                                scope.status = DesignStatus.awaiting_approval
                db.flush()
            except Exception as exc:
                db.rollback()
                if sha != previous_sha:
                    run_git(
                        Path(project.path),
                        "revert",
                        "--no-edit",
                        sha,
                        check=False,
                    )
                raise RuntimeError(
                    f"共享能力更新失败，已回滚代码提交 {sha}；原 HEAD {previous_sha}"
                ) from exc
            run.status = JobStatus.completed
            run.stage = "completed"
            run.commit_sha = sha
            run.branch = branch
            run.impact_analysis = plan.impact_analysis
            run.last_failure = None
            run.solution_options = []
            run.selected_solution = None
            ensure_project_contract(db, project)
            rebuild_interface_document(db, project)
            job.status = JobStatus.completed
            job.progress = 100
            job.message = f"项目功能已完成：{plan.title}"
            job.result = {
                "project_action_id": run.id,
                "commit_sha": sha,
                "branch": branch,
                "capability_changes": [item.model_dump() for item in plan.capability_changes],
                **(
                    {"upgraded_from_implementation_id": upgraded_implementation_id(job)}
                    if upgraded_implementation_id(job)
                    else {}
                ),
            }
            complete_upgraded_implementation(db, job, sha, branch)
            if not bool(plan.impact_analysis.get("documentation_only")):
                allowed_ids = set(
                    db.scalars(
                        select(DesignScope.id).where(DesignScope.project_id == project.id)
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
            try:
                db.commit()
            except Exception as exc:
                db.rollback()
                if sha != previous_sha:
                    run_git(
                        Path(project.path),
                        "revert",
                        "--no-edit",
                        sha,
                        check=False,
                    )
                raise RuntimeError("数据库提交失败，已回滚代码与共享能力变更") from exc
            await publish_project_action(job, project.id)
            if upgraded_implementation_id(job):
                from app.routers.implementations import launch

                launch()
        except asyncio.CancelledError:
            run.status = JobStatus.cancelled
            run.stage = "failed"
            job.status = JobStatus.cancelled
            job.message = "项目功能任务已取消"
            db.commit()
            await publish_project_action(job, project.id)
            raise
        except Exception as exc:
            failure = run.last_failure or {
                "exception_type": type(exc).__name__,
                "message": str(exc),
            }
            run.last_failure = failure
            state = dict(run.repair_state or {})
            state["blocker"] = "internal_error"
            state["internal_error"] = str(exc)
            run.repair_state = state
            run.solution_options = []
            run.selected_solution = None
            run.status = JobStatus.interrupted
            run.stage = "failed"
            job.status = JobStatus.interrupted
            job.error = str(exc)
            job.message = "项目任务执行器发生内部错误，可直接重试"
            previous_result = job.result if isinstance(job.result, dict) else {}
            job.result = previous_result | {
                "project_action_id": run.id,
                "preflight": "project_action_internal_error",
                "internal_error": str(exc),
            }
            db.commit()
            await publish_project_action(job, project.id)
        finally:
            if transaction:
                transaction.cleanup()
