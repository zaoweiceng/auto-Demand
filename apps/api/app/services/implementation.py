import asyncio
import hashlib
import json
import os
import re
import shlex
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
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
    ImplementationBatch,
    ImplementationCommandApproval,
    ImplementationDependency,
    ImplementationRepairRound,
    ImplementationRun,
    Job,
    JobStatus,
    Project,
    SharedCapability,
)
from app.schemas import (
    CommandAutoReviewDecision,
    CommandRiskAssessment,
    CommandRiskDecision,
    DependencyBoundaryAssessment,
    ImplementationImpactAnalysis,
    ImplementationPlan,
    ImplementationRepairPlan,
    ImplementationSolutionOptions,
    RepairCommand,
    TaskBoundaryAssessment,
    TaskBoundaryDecision,
    ValidationCommand,
    ValidationContextPathAssessment,
    ValidationStrategyRecommendation,
)
from app.services.app_settings import command_auto_review_default
from app.services.capabilities import (
    capability_details,
    consolidate_project_capabilities,
    is_external_category,
    reconcile_capabilities_from_repository,
    select_capabilities,
)
from app.services.context import ContextSection, TaskContextAssembler
from app.services.design import (
    active_provider,
    can_implement,
    graph_snapshot,
    latest_technology,
    sync_shared_resources_from_scope,
)
from app.services.initialization import ensure_project_initialized
from app.services.interface_contracts import (
    latest_interface_document,
    rebuild_interface_document,
    resolve_deferred_interfaces_for_provider,
    synchronize_deferred_interfaces,
)
from app.services.llm import OpenAICompatibleClient
from app.services.project_contracts import (
    current_commit,
    ensure_project_contract,
    is_contract_path,
    repair_contract_violations,
    revalidate_contracts,
    validate_local_references,
    validate_scoped_contract_files,
)
from app.services.prompts import (
    COMMAND_AUTO_REVIEW_PROMPT,
    COMMAND_REVISION_PROMPT,
    COMMAND_RISK_ASSESSMENT_PROMPT,
    DEPENDENCY_BOUNDARY_PROMPT,
    IMPLEMENTATION_BOUNDARY_OPTIONS_PROMPT,
    IMPLEMENTATION_DIRECTED_REPAIR_PROMPT,
    IMPLEMENTATION_IMPACT_PROMPT,
    IMPLEMENTATION_PROMPT,
    IMPLEMENTATION_REPAIR_PROMPT,
    IMPLEMENTATION_SOLUTION_OPTIONS_PROMPT,
    PRODUCT_DESIGNER,
    TASK_BOUNDARY_REVIEW_PROMPT,
    DEPENDENCY_BASELINE_EXTRACTION_PROMPT,
    VALIDATION_CONTEXT_PATH_PROMPT,
    VALIDATION_STRATEGY_PROMPT,
)
from app.services.repository_diagnostics import (
    build_repository_diagnostic_bundle,
    detect_repair_cycle,
    validate_plan_against_evidence,
)
from app.services.repository_diagnostics import (
    patch_fingerprint as evidence_patch_fingerprint,
)
from app.services.file_editor import FileEditor
from app.services.workspace import (
    GitWorktreeTransaction,
    configure_git_identity,
    ensure_default_gitignore,
    ensure_within,
    git_status,
    remove_transient_system_files,
    run_git,
    scan_repository,
)

KNOWN_SAFE_COMMANDS = {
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
    "dart",
}
FORBIDDEN_COMMANDS = {
    "sudo",
    "ssh",
    "scp",
    "chown",
    "dd",
    "mkfs",
    "shutdown",
    "reboot",
}
UNSUPPORTED_SHELL_BUILTINS = {
    "alias",
    "export",
    "set",
    "source",
    "unset",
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


@dataclass(frozen=True)
class BoundaryProblemCandidate:
    candidate_id: str
    kind: str
    path: str
    problem: str
    owner_scope_id: str | None = None
    boundary: str | None = None


@dataclass(frozen=True)
class BoundaryIssueSet:
    hard_problems: list[str]
    review_candidates: list[BoundaryProblemCandidate]


class CommandExecutionError(RuntimeError):
    def __init__(self, failure: dict[str, Any]) -> None:
        self.failure = failure
        super().__init__(str(failure.get("message") or "命令执行失败"))


class ApprovalRequired(RuntimeError):
    pass


class UserSolutionRequired(RuntimeError):
    pass


class TaskBoundaryViolation(ValueError):
    def __init__(self, failure: dict[str, Any]) -> None:
        self.failure = failure
        super().__init__(str(failure.get("message") or "实现任务违反边界"))


def concise_implementation_title(
    scope: DesignScope,
    plan: ImplementationPlan,
) -> str:
    title = plan.title.strip() or f"实现{scope.name.strip()}"
    if len(title) <= 40:
        return title
    return f"{title[:39].rstrip()}…"


def plan_fingerprint(plan: ImplementationPlan | dict[str, Any]) -> str:
    payload = plan.model_dump() if isinstance(plan, ImplementationPlan) else plan
    return hashlib.sha256(
        json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()


def design_capability_refs(scope: DesignScope) -> list[str]:
    refs: list[str] = []
    for node in scope.nodes:
        details = node.details or {}
        for key in details.get("capability_refs", []) or []:
            stable_key = str(key or "").strip()
            if stable_key:
                refs.append(stable_key)
    return list(dict.fromkeys(refs))


def materialize_design_capability_refs(db: Session, scope: DesignScope) -> None:
    refs = design_capability_refs(scope)
    if not refs:
        return
    existing = set(
        db.scalars(
            select(SharedCapability.stable_key).where(
                SharedCapability.project_id == scope.project_id,
                SharedCapability.stable_key.in_(refs),
            )
        ).all()
    )
    for stable_key in refs:
        if stable_key in existing:
            continue
        parts = stable_key.split(":")
        category = (
            parts[1]
            if len(parts) >= 3
            and parts[0] == "capability"
            and parts[1]
            in {
                "function",
                "interface",
                "api",
                "type",
                "variable",
                "external_api",
                "external_grpc",
                "external_graphql",
                "external_websocket",
                "external_webhook",
                "external_message_queue",
                "external_database",
                "external_cache",
                "external_object_storage",
                "external_file_transfer",
                "external_function",
                "external_sdk",
                "other",
            }
            else "other"
        )
        db.add(
            SharedCapability(
                project_id=scope.project_id,
                stable_key=stable_key,
                category=category,
                name=f"设计引用共享能力 {stable_key}",
                summary="由已确认设计中的 capability_refs 自动补全的共享契约占位。",
                provider=scope.name,
                source="design",
                status="needs_review",
                implementation_status="planned",
                instructions={
                    "contract_role": "design_constraint",
                    "usage_semantics": (
                        "该共享能力来自设计引用，是调用者和实现者需要遵循的契约；"
                        "待确认状态不代表禁止引用，只表示契约细节仍需补充。"
                    ),
                    "implementation_requirement": (
                        "implementation_status 表示代码落地进度，不影响契约可见性。"
                    ),
                },
            )
        )


def merge_capability_contexts(
    selected: list[dict[str, Any]],
    design_referenced: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in [*selected, *design_referenced]:
        stable_key = str(item.get("stable_key") or "").strip()
        if not stable_key or stable_key in seen:
            continue
        seen.add(stable_key)
        merged.append(item)
    return merged


def _build_external_availability_hint(db: Session, project_id: str) -> str:
    """Build a non-blocking hint about external capability availability."""
    from app.services.capabilities import is_external_category

    capabilities = list(
        db.scalars(
            select(SharedCapability).where(
                SharedCapability.project_id == project_id,
            )
        ).all()
    )
    unavailable = [
        item.name
        for item in capabilities
        if is_external_category(item.category)
        and item.availability_status == "unavailable"
    ]
    if unavailable:
        return (
            f"以下外部能力当前不可用（最近一次测试失败），实现时请做好降级处理："
            f"{'、'.join(unavailable)}。但请不要因此阻塞实现计划。"
        )
    unknown = [
        item.name
        for item in capabilities
        if is_external_category(item.category)
        and item.availability_status == "unknown"
    ]
    if unknown:
        return (
            f"以下外部能力尚未经过可用性测试：{'、'.join(unknown)}。"
            f"请假设其可用并继续实现，后续可通过测试确认。"
        )
    return ""


def infer_owned_paths(plan: ImplementationPlan) -> list[str]:
    paths: set[str] = set()
    contract_changes = set(plan.contract_changes)
    for item in plan.files:
        raw_path = str(item.get("path") or "")
        if not raw_path or raw_path in contract_changes:
            continue
        path = Path(raw_path)
        paths.add(path.parts[0] if len(path.parts) == 1 else "/".join(path.parts[:2]))
    return sorted(paths)


def normalize_contract_changes(plan: ImplementationPlan) -> ImplementationPlan:
    contract_changes = set(plan.contract_changes)
    for item in plan.files:
        path = str(item.get("path") or "")
        if path and is_contract_path(path):
            contract_changes.add(path)
    if contract_changes != set(plan.contract_changes):
        plan.contract_changes = sorted(contract_changes)
    return plan


def strip_captured_output_redirection(command: str) -> str:
    return re.sub(
        r"\s*(?:[12]?>>?\s*/dev/null|[12]?>&\d+|&>\s*/dev/null)\b",
        "",
        command,
    ).strip()


def strip_success_fallback(command: str) -> str:
    return re.sub(r"\s*\|\|\s*(?:true|:|exit\s+0)\s*$", "", command).strip()


def split_shell_sequence(command: str) -> list[str]:
    segments: list[str] = []
    current: list[str] = []
    quote: str | None = None
    index = 0
    while index < len(command):
        char = command[index]
        if quote:
            current.append(char)
            if char == quote:
                quote = None
            index += 1
            continue
        if char in {"'", '"'}:
            quote = char
            current.append(char)
            index += 1
            continue
        if char == ";":
            segment = "".join(current).strip()
            if segment:
                segments.append(segment)
            current = []
            index += 1
            continue
        if char == "&" and index + 1 < len(command) and command[index + 1] == "&":
            segment = "".join(current).strip()
            if segment:
                segments.append(segment)
            current = []
            index += 2
            continue
        current.append(char)
        index += 1
    segment = "".join(current).strip()
    if segment:
        segments.append(segment)
    return segments


def split_validation_command(command: str) -> list[str]:
    command = strip_captured_output_redirection(command)
    command = strip_success_fallback(command)
    segments = split_shell_sequence(command)
    if len(segments) <= 1:
        return [command]
    commands: list[str] = []
    cwd_segment: str | None = None
    for segment in segments:
        if not segment:
            continue
        try:
            argv = shlex.split(segment)
        except ValueError:
            return [command]
        if argv[:1] == ["cd"]:
            cwd_segment = segment
            continue
        commands.append(f"{cwd_segment} && {segment}" if cwd_segment else segment)
    return commands or ([cwd_segment] if cwd_segment else [command])


def normalize_validation_commands(plan: ImplementationPlan) -> ImplementationPlan:
    normalized: list[ValidationCommand] = []
    changed = False
    for item in plan.validation.commands:
        commands = split_validation_command(item.command)
        if commands != [item.command]:
            changed = True
        for command in commands:
            normalized.append(item.model_copy(update={"command": command}))
    if changed:
        plan.validation.commands = normalized
    return plan


def is_validation_context_path(path: str) -> bool:
    candidate = Path(path)
    return is_contract_path(path) or candidate.name in ROOT_ORGANIZATION_FILES


def normalize_project_relative_path(path: str, project_root: Path | None = None) -> str:
    raw_path = str(path or "").strip()
    if not raw_path:
        raise ValueError("验证命令包含空路径")
    candidate = Path(raw_path)
    if candidate.is_absolute():
        if project_root is None:
            raise ValueError(f"验证命令引用了无法确认归属的绝对路径：{raw_path}")
        root = project_root.resolve()
        try:
            within = ensure_within(root, candidate)
        except ValueError as exc:
            raise ValueError(f"验证命令引用了项目目录外路径：{raw_path}") from exc
        return within.relative_to(root).as_posix() or "."
    normalized = Path(raw_path).as_posix().rstrip("/")
    if ".." in Path(normalized).parts:
        raise ValueError(f"验证命令引用了项目目录外相对路径：{raw_path}")
    return normalized or "."


def external_validation_paths(
    plan: ImplementationPlan,
    project_root: Path | None,
) -> list[str]:
    declared_boundaries = set([*plan.owned_paths, *plan.validation.owned_paths])
    paths: list[str] = []
    for item in plan.validation.commands:
        for raw_path in item.paths:
            path = normalize_project_relative_path(raw_path, project_root)
            if any(path_is_within_boundary(path, boundary) for boundary in declared_boundaries):
                continue
            paths.append(path)
    return list(dict.fromkeys(paths))


async def assess_validation_context_paths(
    project: Project,
    scope: DesignScope,
    plan: ImplementationPlan,
    client: OpenAICompatibleClient,
    repository_context: str,
) -> set[str]:
    paths = external_validation_paths(plan, Path(project.path))
    if not paths:
        return set()
    result = await client.complete_json(
        system=PRODUCT_DESIGNER.format(language=ui_language_name()),
        prompt=VALIDATION_CONTEXT_PATH_PROMPT.format(
            project=json.dumps(
                {
                    "name": project.name,
                    "goal": project.goal,
                    "description": project.description,
                    "path": project.path,
                },
                ensure_ascii=False,
            ),
            scope=json.dumps(graph_snapshot(scope), ensure_ascii=False),
            plan=json.dumps(plan.model_dump(), ensure_ascii=False)[:30_000],
            paths=json.dumps(paths, ensure_ascii=False),
            repository=repository_context,
            language=ui_language_name(),
        ),
        schema=ValidationContextPathAssessment,
    )
    decisions = {item.path: item for item in result.decisions}
    allowed: set[str] = set()
    for path in paths:
        decision = decisions.get(path)
        if (
            decision
            and decision.allow
            and decision.classification not in {"other_module", "unsafe"}
        ):
            allowed.add(path)
    return allowed


def refresh_batch_status(db: Session, run: ImplementationRun) -> None:
    if not run.batch_id:
        return
    batch = db.get(ImplementationBatch, run.batch_id)
    if not batch:
        return
    statuses = list(
        db.scalars(
            select(ImplementationRun.status).where(ImplementationRun.batch_id == batch.id)
        ).all()
    )
    if statuses and all(status == JobStatus.completed for status in statuses):
        batch.status = "completed"
    elif any(status == JobStatus.running for status in statuses):
        batch.status = "running"
    elif any(status in {JobStatus.failed, JobStatus.interrupted, JobStatus.cancelled} for status in statuses):
        batch.status = "blocked"
    elif any(status == JobStatus.queued for status in statuses):
        batch.status = "queued"


def refresh_dependent_jobs(db: Session, run: ImplementationRun) -> None:
    dependencies = list(
        db.scalars(
            select(ImplementationDependency).where(ImplementationDependency.depends_on_id == run.id)
        ).all()
    )
    for dependency in dependencies:
        parent = db.get(ImplementationRun, dependency.implementation_id)
        job = db.get(Job, parent.job_id) if parent and parent.job_id else None
        if not parent or not job or parent.status != JobStatus.queued:
            continue
        if run.status == JobStatus.completed:
            job.message = "子级依赖已完成，等待执行"
        elif run.status in {
            JobStatus.failed,
            JobStatus.interrupted,
            JobStatus.cancelled,
        }:
            job.message = "等待失败或中断的子级任务恢复"


async def analyze_implementation_impact(
    db: Session,
    project: Project,
    scopes: list[DesignScope],
) -> ImplementationImpactAnalysis:
    candidates = [
        {
            "scope_id": scope.id,
            "parent_scope_id": scope.parent_scope_id,
            "name": scope.name,
            "revision": scope.revision,
            "implemented_revision": scope.implemented_revision,
            "implementation_status": scope.implementation_status,
            "design": graph_snapshot(scope),
        }
        for scope in scopes
    ]
    mandatory = {scope.id for scope in scopes if scope.implemented_revision is None}
    candidates_ids = {
        scope.id
        for scope in scopes
        if scope.id in mandatory
        or scope.implementation_status != "up_to_date"
        or scope.revision != scope.implemented_revision
    }
    try:
        provider = active_provider(db)
        client = OpenAICompatibleClient(provider)
        context = await TaskContextAssembler(
            db,
            project,
            provider,
            client=client,
        ).assemble(
            task="分析实现批次影响范围",
            fixed_prompt_tokens=2000,
            sections=[
                ContextSection(
                    "design",
                    "候选设计层级",
                    candidates,
                    [f"scope:{item['scope_id']}" for item in candidates],
                    100,
                )
            ],
        )
        result = await client.complete_json(
            system=PRODUCT_DESIGNER.format(language=ui_language_name()),
            prompt=IMPLEMENTATION_IMPACT_PROMPT.format(
                scopes=context,
                language=ui_language_name(),
            ),
            schema=ImplementationImpactAnalysis,
        )
    except Exception:
        return ImplementationImpactAnalysis(
            summary="根据设计 revision 和实现状态确定受影响模块",
            affected=[
                {"scope_id": scope.id, "reason": "尚未实现或设计存在待实现变更"}
                for scope in scopes
                if scope.id in candidates_ids
            ],
        )
    allowed = candidates_ids
    affected = {item.scope_id: item for item in result.affected if item.scope_id in allowed}
    for scope in scopes:
        if scope.id in mandatory and scope.id not in affected:
            affected[scope.id] = {
                "scope_id": scope.id,
                "reason": "尚未实现或设计 revision 尚未落地",
            }
    return ImplementationImpactAnalysis(
        summary=result.summary,
        affected=list(affected.values()),
    )


async def auto_review_pending_commands(
    db: Session,
    project: Project,
    run: ImplementationRun,
) -> list[ImplementationCommandApproval]:
    if not run.auto_command_review:
        return []
    approvals = pending_approvals(db, run.id)
    if not approvals:
        return []
    contract = ensure_project_contract(db, project)
    source_commit_sha = current_commit(Path(project.path))
    current_plan_fingerprint = plan_fingerprint(run.plan)
    client = None
    provider = None
    client_error = ""
    try:
        provider = active_provider(db)
        client = OpenAICompatibleClient(provider)
    except Exception as exc:
        client_error = str(exc)
    reviewed: list[ImplementationCommandApproval] = []
    for approval in approvals:
        if (
            (approval.source_commit_sha and approval.source_commit_sha != source_commit_sha)
            or (
                approval.contract_fingerprint
                and approval.contract_fingerprint != contract.fingerprint
            )
            or (approval.plan_fingerprint and approval.plan_fingerprint != current_plan_fingerprint)
        ):
            approval.status = "stale"
            approval.auto_review = {
                "decision": "manual_review",
                "confidence": "high",
                "reason": "审批上下文已过期，必须基于当前提交和项目契约重新生成",
                "safeguards": [],
            }
            reviewed.append(approval)
            continue
        hard_risk, hard_reason = classify_command(approval.command)
        if hard_risk == "forbidden":
            decision = CommandAutoReviewDecision(
                decision="manual_review",
                confidence="high",
                reason=f"永久安全规则禁止自动执行：{hard_reason}",
                safeguards=[],
            )
        elif client is None:
            decision = CommandAutoReviewDecision(
                decision="manual_review",
                confidence="low",
                reason=f"自动审核不可用：{client_error}",
                safeguards=[],
            )
        else:
            try:
                context = await assemble_implementation_recovery_context(
                    db,
                    project,
                    provider,
                    client,
                    task="审核组件命令风险",
                    run=run,
                    repository_root=Path(project.path),
                )
                decision = await client.complete_json(
                    system=PRODUCT_DESIGNER.format(language=ui_language_name()),
                    prompt=COMMAND_AUTO_REVIEW_PROMPT.format(
                        command=approval.command,
                        reason=approval.reason,
                        impact=approval.impact,
                        plan=context,
                        failure="已包含在任务上下文中。",
                        history="已包含在任务上下文中。",
                        repository="已包含在任务上下文中。",
                        contract="已包含在任务上下文的机器接口清单中。",
                        source_commit_sha=source_commit_sha or "无提交",
                        plan_fingerprint=current_plan_fingerprint,
                        language=ui_language_name(),
                    ),
                    schema=CommandAutoReviewDecision,
                )
            except Exception as exc:
                decision = CommandAutoReviewDecision(
                    decision="manual_review",
                    confidence="low",
                    reason=f"自动审核无法完成：{exc}",
                    safeguards=[],
                )
        approval.auto_review = decision.model_dump()
        approval.auto_reviewed_at = datetime.now(UTC)
        if (
            decision.decision == "auto_approve"
            and decision.confidence == "high"
            and hard_risk != "forbidden"
        ):
            approval.status = "approved"
        reviewed.append(approval)
    db.flush()
    return reviewed


async def precompute_batch_dependency_baseline(
    db: Session,
    project: Project,
) -> dict[str, Any] | None:
    """为一个实现批次预计算依赖基线（同一仓库快照下所有 scope 通用）。

    失败时返回 None，调用方回退到逐个 scope 计算，保证正确性不受影响。
    """
    try:
        provider = active_provider(db)
        client = OpenAICompatibleClient(provider)
        return await extract_dependency_baseline(
            db, project, Path(project.path), client
        )
    except Exception:
        return None


async def generate_implementation_plan(
    db: Session,
    project: Project,
    scope: DesignScope,
    instruction: str = "",
    *,
    precomputed_dependency_baseline: dict[str, Any] | None = None,
) -> tuple[ImplementationPlan, str, str | None]:
    allowed, reason = can_implement(db, scope)
    if not allowed:
        raise ValueError(reason)
    sync_shared_resources_from_scope(db, scope)
    materialize_design_capability_refs(db, scope)
    db.flush()
    repository = scan_repository(Path(project.path), max_files=300)
    contract = ensure_project_contract(db, project)
    provider = active_provider(db)
    client = OpenAICompatibleClient(provider)
    language = ui_language_name()
    capabilities = await select_capabilities(
        db,
        project.id,
        json.dumps(
            {
                "operation": "implementation_plan",
                "scope": graph_snapshot(scope),
                "instruction": instruction,
            },
            ensure_ascii=False,
        ),
        client=client,
    )
    design_capabilities = capability_details(
        db,
        project.id,
        design_capability_refs(scope),
        limit=None,
    )
    capabilities = merge_capability_contexts(capabilities, design_capabilities)
    # 同一 batch 内依赖基线一致，可由调用方预计算后注入，避免逐个 scope 重复扫仓库 + LLM。
    if precomputed_dependency_baseline is not None:
        dependency_baseline = dict(precomputed_dependency_baseline)
    else:
        dependency_baseline = await extract_dependency_baseline(
            db, project, Path(project.path), client
        )
    # 合并项目初始化时存储的依赖基线
    if project.dependency_baseline:
        stored = project.dependency_baseline
        if isinstance(stored, dict):
            dependency_baseline.setdefault("resolved_at", stored.get("resolved_at"))
            dependency_baseline.setdefault("package_managers", stored.get("package_managers", []))
            if stored.get("lockfiles"):
                existing = set(dependency_baseline.get("lockfiles", []))
                for lf in stored.get("lockfiles", []):
                    if lf not in existing:
                        dependency_baseline.setdefault("lockfiles", []).append(lf)
    task_context = await TaskContextAssembler(
        db,
        project,
        provider,
        client=client,
    ).assemble(
        task=f"实现组件：{scope.name}",
        fixed_prompt_tokens=5000,
        sections=[
            ContextSection(
                "repository",
                "相关仓库结构",
                repository,
                ["repository"],
                90,
            ),
            ContextSection(
                "design",
                "当前组件设计",
                graph_snapshot(scope),
                [f"scope:{scope.id}"],
                100,
            ),
            ContextSection(
                "design",
                "技术路线",
                latest_technology(db, project.id, require_approved=True),
                ["technology-route"],
                80,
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
                contract.snapshot,
                ["project-contract"],
                95,
            ),
            ContextSection(
                "design",
                "共享能力",
                capabilities,
                ["shared-capabilities"],
                70,
            ),
            ContextSection(
                "repository",
                "依赖基线",
                dependency_baseline,
                ["dependency-baseline"],
                85,
            ),
        ],
    )
    # Append external capability availability hint (non-blocking)
    external_avail = _build_external_availability_hint(db, project.id)
    avail_note = f"\n注意（非阻断）：{external_avail}" if external_avail else ""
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
            repository=task_context,
            design="已包含在仓库上下文的当前组件设计 section 中。",
            technology="已包含在仓库上下文的技术路线 section 中。",
            shared="已包含在仓库上下文的共享能力 section 中。",
            contract="已包含在仓库上下文的项目契约与机器接口清单 section 中。",
            instruction=(
                (
                    "这是已实现模块的增量修改。必须保留现有实现，只生成完成当前"
                    "设计 revision 所需的最小增量文件变更。"
                    + (f"\n用户意见：{instruction.strip()}" if instruction.strip() else "")
                    + avail_note
                )
                if scope.implemented_revision is not None
                else (instruction.strip() or "无额外修改意见。") + avail_note
            ),
            language=language,
        ),
        schema=ImplementationPlan,
    )
    normalize_contract_changes(plan)
    normalize_validation_commands(plan)
    if not plan.owned_paths:
        plan.owned_paths = infer_owned_paths(plan)
    referenced_capabilities = {
        stable_key
        for key in plan.capability_refs
        if (stable_key := str(key or "").strip())
    }
    if referenced_capabilities:
        existing_capabilities = set(
            db.scalars(
                select(SharedCapability.stable_key).where(
                    SharedCapability.project_id == project.id,
                    SharedCapability.stable_key.in_(referenced_capabilities),
                )
            ).all()
        )
        invalid_refs = sorted(referenced_capabilities - existing_capabilities)
        if invalid_refs:
            raise ValueError(
                "实现计划引用了不存在的共享能力"
                "（共享能力即使尚未实现，也可以作为接口、类型或变量契约引用）："
                + "、".join(invalid_refs)
            )
    allowed_validation_context_paths = await assess_validation_context_paths(
        project,
        scope,
        plan,
        client,
        task_context,
    )
    if allowed_validation_context_paths:
        plan.validation.owned_paths = sorted(
            set(plan.validation.owned_paths) | allowed_validation_context_paths
        )
    validate_plan(
        plan,
        project_root=Path(project.path),
        allowed_validation_context_paths=allowed_validation_context_paths,
        enforce_command_safety=False,
        strict_files=False,
    )
    dependency_boundary = await assess_dependency_boundary(
        plan,
        Path(project.path),
        _extract_dependency_baseline(repository),
        client,
    )
    if dependency_boundary.crosses_boundary:
        # 区分纯增量依赖变更和修改性依赖变更
        if _is_additive_dependency_change(
            dependency_boundary.boundary_files,
            plan,
            Path(project.path),
        ):
            # 纯增量依赖变更：自动纳入计划，标记为 contract_changes
            for bf in dependency_boundary.boundary_files:
                if bf not in plan.contract_changes:
                    plan.contract_changes.append(bf)
        else:
            boundary_list = "、".join(dependency_boundary.boundary_files)
            raise TaskBoundaryViolation(
                {
                    "exit_code": 126,
                    "exception_type": "TaskBoundaryViolation",
                    "message": (
                        "实现计划跨越了依赖边界，涉及文件："
                        + (boundary_list or "无具体文件列表")
                        + "。原因："
                        + dependency_boundary.reason
                        + "。应交由全局环境准备任务统一、串行地安装依赖并维护项目全局环境，"
                        "避免各组件各自改动全局环境。"
                    ),
                    "output": dependency_boundary.reason,
                    "boundary_files": list(dependency_boundary.boundary_files),
                    "boundary_kind": "dependency",
                    "recommended_escalation": "provision_environment",
                }
            )
    await review_and_validate_plan_contract_boundaries(
        db,
        project,
        scope,
        plan,
        client,
        task_context,
    )
    return plan, contract.fingerprint, current_commit(Path(project.path))


async def preview_implementation(
    db: Session,
    project: Project,
    scope: DesignScope,
    instruction: str = "",
    *,
    batch_id: str | None = None,
    force_new: bool = False,
    precomputed_dependency_baseline: dict[str, Any] | None = None,
) -> ImplementationRun:
    plan, contract_fingerprint, planned_commit_sha = await generate_implementation_plan(
        db,
        project,
        scope,
        instruction,
        precomputed_dependency_baseline=precomputed_dependency_baseline,
    )
    run = None
    if not force_new:
        statement = (
            select(ImplementationRun)
            .where(
                ImplementationRun.scope_id == scope.id,
                ImplementationRun.job_id.is_(None),
                ImplementationRun.status == JobStatus.queued,
            )
            .order_by(ImplementationRun.updated_at.desc())
        )
        if batch_id:
            statement = statement.where(ImplementationRun.batch_id == batch_id)
        run = db.scalar(statement)
    plan_type = "incremental" if scope.implemented_revision is not None else "full"
    checkpoint = db.scalar(
        select(GitCheckpoint)
        .join(
            ImplementationRun,
            GitCheckpoint.implementation_id == ImplementationRun.id,
        )
        .where(
            ImplementationRun.scope_id == scope.id,
            ImplementationRun.status == JobStatus.completed,
        )
        .order_by(GitCheckpoint.created_at.desc())
    )
    if run:
        run.plan = plan.model_dump()
        run.summary = concise_implementation_title(scope, plan)
        run.stage = "queued"
        run.repair_attempts = 0
        run.cumulative_repairs = []
        run.last_failure = None
        run.solution_options = []
        run.selected_solution = None
        run.batch_id = batch_id
        run.design_revision = scope.revision
        run.base_commit_sha = checkpoint.commit_sha if checkpoint else None
        run.plan_type = plan_type
        run.planned_commit_sha = planned_commit_sha
        run.contract_fingerprint = contract_fingerprint
        run.plan_fingerprint = plan_fingerprint(plan)
        run.contract_repair_attempts = 0
    else:
        run = ImplementationRun(
            project_id=project.id,
            scope_id=scope.id,
            status=JobStatus.queued,
            plan=plan.model_dump(),
            summary=concise_implementation_title(scope, plan),
            batch_id=batch_id,
            design_revision=scope.revision,
            base_commit_sha=checkpoint.commit_sha if checkpoint else None,
            plan_type=plan_type,
            planned_commit_sha=planned_commit_sha,
            contract_fingerprint=contract_fingerprint,
            plan_fingerprint=plan_fingerprint(plan),
            auto_command_review=command_auto_review_default(db),
        )
        db.add(run)
    db.commit()
    db.refresh(run)
    return run


def _validate_changes(changes: object, path: str) -> None:
    if not isinstance(changes, list) or not changes:
        raise ValueError(f"changes 必须是非空数组：{path}")
    for i, change in enumerate(changes):
        if not isinstance(change, dict):
            raise ValueError(f"changes[{i}] 必须是对象：{path}")
        start = change.get("start_line")
        end = change.get("end_line")
        content = change.get("content")
        if not isinstance(start, int) or start < 1:
            raise ValueError(f"changes[{i}].start_line 必须是正整数：{path}")
        if not isinstance(end, int) or end < start:
            raise ValueError(f"changes[{i}].end_line 必须 >= start_line：{path}")
        if not isinstance(content, str):
            raise ValueError(f"changes[{i}].content 必须是字符串：{path}")


def validate_plan(
    plan: ImplementationPlan,
    *,
    project_root: Path | None = None,
    allowed_validation_context_paths: set[str] | None = None,
    enforce_command_safety: bool = True,
    strict_files: bool = True,
) -> None:
    normalize_validation_commands(plan)
    if plan.validation.mode != "component":
        raise ValueError("组件实现计划的 validation.mode 必须是 component")
    paths: list[Path] = []
    for operation in plan.files:
        action = operation.get("action")
        if not strict_files and (action is None or action not in {"create", "update", "delete"}):
            action = "update"
        if action not in {"create", "update", "delete"}:
            raise ValueError("文件操作只允许新建、修改或删除")
        path = str(operation.get("path", ""))
        if not path:
            if strict_files:
                raise ValueError("文件操作缺少 path 字段")
            continue
        normalized_path = Path(path)
        if normalized_path.is_absolute() or ".." in normalized_path.parts:
            if strict_files:
                raise ValueError(f"无效的相对文件路径：{path}")
            continue
        if strict_files and action != "delete":
            if action == "update" and "changes" in operation:
                _validate_changes(operation["changes"], path)
            else:
                content = operation.get("content")
                if not isinstance(content, str):
                    raise ValueError(f"文件操作必须包含完整内容：{path}")
        paths.append(normalized_path)
    validate_project_structure(paths)
    declared_boundaries = set([*plan.owned_paths, *plan.validation.owned_paths])
    for item in plan.validation.commands:
        if enforce_command_safety:
            risk, reason = classify_command(item.command)
            if risk == "forbidden":
                raise ValueError(reason)
        for path in item.paths:
            normalized_path = normalize_project_relative_path(path, project_root)
            if any(
                path_is_within_boundary(normalized_path, boundary)
                for boundary in declared_boundaries
            ):
                continue
            if (
                allowed_validation_context_paths is not None
                and normalized_path in allowed_validation_context_paths
            ):
                continue
            if allowed_validation_context_paths is None and is_validation_context_path(normalized_path):
                continue
            raise ValueError(
                "组件验证命令引用了非本任务拥有的普通文件路径："
                f"{normalized_path}。验证可引用必要的项目配置或契约文件；"
                "若确实需要修改其他模块实现，应升级为项目级任务或契约任务。"
            )


def path_is_within_boundary(path: str, boundary: str) -> bool:
    normalized_path = Path(path).as_posix().rstrip("/")
    normalized_boundary = Path(boundary).as_posix().rstrip("/")
    return normalized_path == normalized_boundary or normalized_path.startswith(
        f"{normalized_boundary}/"
    )


def historical_file_owners(
    db: Session,
    project_id: str,
) -> dict[str, str]:
    owners: dict[str, str] = {}
    runs = db.scalars(
        select(ImplementationRun).where(
            ImplementationRun.project_id == project_id,
            ImplementationRun.status == JobStatus.completed,
        )
    ).all()
    for run in runs:
        try:
            plan = ImplementationPlan.model_validate(run.plan)
        except Exception:
            continue
        for item in plan.files:
            path = str(item.get("path") or "")
            if path:
                owners[path] = run.scope_id
    return owners


def historical_boundary_owners(
    db: Session,
    project_id: str,
) -> list[tuple[str, str]]:
    owners: list[tuple[str, str]] = []
    runs = db.scalars(
        select(ImplementationRun).where(
            ImplementationRun.project_id == project_id,
            ImplementationRun.status == JobStatus.completed,
        )
    ).all()
    for run in runs:
        try:
            plan = ImplementationPlan.model_validate(run.plan)
        except Exception:
            continue
        boundaries = plan.owned_paths or infer_owned_paths(plan)
        owners.extend((boundary, run.scope_id) for boundary in boundaries)
    return owners


def task_boundary_candidate_id(
    *,
    kind: str,
    path: str,
    problem: str,
    owner_scope_id: str | None = None,
    boundary: str | None = None,
) -> str:
    payload = json.dumps(
        {
            "kind": kind,
            "path": path,
            "problem": problem,
            "owner_scope_id": owner_scope_id,
            "boundary": boundary,
        },
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def make_boundary_candidate(
    *,
    kind: str,
    path: str,
    problem: str,
    owner_scope_id: str | None = None,
    boundary: str | None = None,
) -> BoundaryProblemCandidate:
    return BoundaryProblemCandidate(
        candidate_id=task_boundary_candidate_id(
            kind=kind,
            path=path,
            problem=problem,
            owner_scope_id=owner_scope_id,
            boundary=boundary,
        ),
        kind=kind,
        path=path,
        problem=problem,
        owner_scope_id=owner_scope_id,
        boundary=boundary,
    )


def _ancestor_scope_ids(db: Session, scope: DesignScope) -> set[str]:
    ancestors: set[str] = set()
    current = scope
    while current.parent_scope_id:
        parent = db.get(DesignScope, current.parent_scope_id)
        if not parent:
            break
        ancestors.add(parent.id)
        current = parent
    return ancestors


def collect_plan_boundary_issues(
    db: Session,
    project: Project,
    scope: DesignScope,
    plan: ImplementationPlan,
) -> BoundaryIssueSet:
    contract_changes = set(plan.contract_changes)
    owned_paths = plan.owned_paths or infer_owned_paths(plan)
    owners = historical_file_owners(db, project.id)
    boundary_owners = historical_boundary_owners(db, project.id)
    ancestors = _ancestor_scope_ids(db, scope)
    hard_problems: list[str] = []
    review_candidates: list[BoundaryProblemCandidate] = []
    for item in plan.files:
        path = str(item.get("path") or "")
        if is_contract_path(path):
            if path not in contract_changes:
                hard_problems.append(f"共享契约文件未声明 contract_changes：{path}")
            continue
        if not any(path_is_within_boundary(path, boundary) for boundary in owned_paths):
            problem = f"文件超出当前任务 owned_paths：{path}"
            review_candidates.append(
                make_boundary_candidate(
                    kind="outside_owned_paths",
                    path=path,
                    problem=problem,
                )
            )
        owner = owners.get(path)
        if owner and owner != scope.id and owner not in ancestors:
            problem = f"文件 {path} 已由其他设计层级拥有，必须提升为项目级或契约任务"
            review_candidates.append(
                make_boundary_candidate(
                    kind="historical_file_owner",
                    path=path,
                    problem=problem,
                    owner_scope_id=owner,
                )
            )
        conflicting_boundary = next(
            (
                (boundary, owner_scope_id)
                for boundary, owner_scope_id in boundary_owners
                if owner_scope_id != scope.id
                and owner_scope_id not in ancestors
                and path_is_within_boundary(path, boundary)
            ),
            None,
        )
        if conflicting_boundary:
            problem = f"文件 {path} 进入其他层级拥有的边界 {conflicting_boundary[0]}，禁止跨模块写入"
            review_candidates.append(
                make_boundary_candidate(
                    kind="historical_boundary_owner",
                    path=path,
                    problem=problem,
                    owner_scope_id=conflicting_boundary[1],
                    boundary=conflicting_boundary[0],
                )
            )
    undeclared = [
        path
        for path in contract_changes
        if path not in {str(item.get("path") or "") for item in plan.files}
    ]
    if undeclared:
        hard_problems.append("contract_changes 包含未实际修改的文件：" + "、".join(undeclared))
    return BoundaryIssueSet(hard_problems, review_candidates)


def boundary_candidate_payload(candidate: BoundaryProblemCandidate) -> dict[str, str | None]:
    return {
        "candidate_id": candidate.candidate_id,
        "kind": candidate.kind,
        "path": candidate.path,
        "problem": candidate.problem,
        "owner_scope_id": candidate.owner_scope_id,
        "boundary": candidate.boundary,
    }


def accepted_boundary_decision_ids(
    plan: ImplementationPlan,
    candidates: list[BoundaryProblemCandidate],
) -> set[str]:
    decisions = {decision.candidate_id: decision for decision in plan.boundary_decisions}
    accepted: set[str] = set()
    for candidate in candidates:
        decision = decisions.get(candidate.candidate_id)
        if (
            decision
            and decision.allow
            and decision.path == candidate.path
            and decision.problem == candidate.problem
            and decision.owner_scope_id == candidate.owner_scope_id
            and decision.boundary == candidate.boundary
            and decision.classification not in {"other_module", "unsafe"}
        ):
            accepted.add(candidate.candidate_id)
    return accepted


def raise_task_boundary_violation(problems: list[str]) -> None:
    if problems:
        raise TaskBoundaryViolation(
            {
                "exit_code": 126,
                "exception_type": "TaskBoundaryViolation",
                "message": "实现计划违反任务边界：\n" + "\n".join(problems),
                "output": "\n".join(problems),
                "boundary_problems": problems,
                "recommended_escalation": (
                    "upgrade_contract"
                    if any(
                        "共享契约" in problem or "contract_changes" in problem
                        for problem in problems
                    )
                    else "upgrade_project"
                ),
            }
        )


async def assess_task_boundary_candidates(
    project: Project,
    scope: DesignScope,
    plan: ImplementationPlan,
    candidates: list[BoundaryProblemCandidate],
    client: OpenAICompatibleClient,
    repository_context: str,
) -> list[TaskBoundaryDecision]:
    if not candidates:
        return []
    result = await client.complete_json(
        system=PRODUCT_DESIGNER.format(language=ui_language_name()),
        prompt=TASK_BOUNDARY_REVIEW_PROMPT.format(
            project=json.dumps(
                {
                    "name": project.name,
                    "goal": project.goal,
                    "description": project.description,
                    "path": project.path,
                },
                ensure_ascii=False,
            ),
            scope=json.dumps(graph_snapshot(scope), ensure_ascii=False),
            plan=json.dumps(
                plan.model_copy(update={"boundary_decisions": []}).model_dump(),
                ensure_ascii=False,
            )[:30_000],
            candidates=json.dumps(
                [boundary_candidate_payload(candidate) for candidate in candidates],
                ensure_ascii=False,
            ),
            repository=repository_context,
            language=ui_language_name(),
        ),
        schema=TaskBoundaryAssessment,
    )
    returned = {decision.candidate_id: decision for decision in result.decisions}
    decisions: list[TaskBoundaryDecision] = []
    for candidate in candidates:
        decision = returned.get(candidate.candidate_id)
        if not decision or decision.path != candidate.path:
            decisions.append(
                TaskBoundaryDecision(
                    candidate_id=candidate.candidate_id,
                    path=candidate.path,
                    problem=candidate.problem,
                    allow=False,
                    classification="unsafe",
                    reason="模型未返回与候选完全匹配的边界裁决",
                    owner_scope_id=candidate.owner_scope_id,
                    boundary=candidate.boundary,
                )
            )
            continue
        allow = decision.allow and decision.classification not in {"other_module", "unsafe"}
        reason = decision.reason.strip() or "模型未提供边界裁决原因"
        if decision.allow and not allow:
            reason = f"{reason}；分类为 {decision.classification}，不能放行写入"
        decisions.append(
            TaskBoundaryDecision(
                candidate_id=candidate.candidate_id,
                path=candidate.path,
                problem=candidate.problem,
                allow=allow,
                classification=decision.classification,
                reason=reason,
                owner_scope_id=candidate.owner_scope_id,
                boundary=candidate.boundary,
            )
        )
    return decisions


def validate_plan_contract_boundaries(
    db: Session,
    project: Project,
    scope: DesignScope,
    plan: ImplementationPlan,
) -> None:
    issues = collect_plan_boundary_issues(db, project, scope, plan)
    accepted = accepted_boundary_decision_ids(plan, issues.review_candidates)
    problems = [
        *issues.hard_problems,
        *[
            candidate.problem
            for candidate in issues.review_candidates
            if candidate.candidate_id not in accepted
        ],
    ]
    raise_task_boundary_violation(problems)


async def assess_dependency_boundary(
    plan: ImplementationPlan | dict[str, Any],
    project_root: Path,
    dependency_baseline: dict[str, Any] | None,
    client: OpenAICompatibleClient,
) -> DependencyBoundaryAssessment:
    """Use LLM to judge whether the plan's file changes cross dependency boundaries."""
    repository = scan_repository(project_root, max_files=200)
    plan_files = json.dumps(
        [
            {
                "path": str(item.get("path", "")),
                "action": item.get("action", "unknown"),
            }
            for item in (plan.files if hasattr(plan, "files") else plan.get("files", []))
        ],
        ensure_ascii=False,
    )
    baseline = json.dumps(dependency_baseline or {}, ensure_ascii=False)
    result = await client.complete_json(
        system=PRODUCT_DESIGNER.format(language=ui_language_name()),
        prompt=DEPENDENCY_BOUNDARY_PROMPT.format(
            plan_files=plan_files,
            repository=json.dumps(repository, ensure_ascii=False),
            baseline=baseline,
            language=ui_language_name(),
        ),
        schema=DependencyBoundaryAssessment,
    )
    return result


def _extract_dependency_baseline(repository: dict[str, Any]) -> dict[str, Any]:
    """Extract dependency baseline info from a repository scan result."""
    file_tree = repository.get("file_tree", [])
    files: dict[str, str] = repository.get("files", {})
    manifests: list[str] = []
    lockfiles: list[str] = []
    for entry in file_tree:
        path = str(entry.get("path") or entry if isinstance(entry, str) else "")
        name = Path(path).name
        if name in DEPENDENCY_MANIFEST_NAMES:
            manifests.append(path)
        if name.endswith(".lock") or name in {"go.sum", "yarn.lock", "package-lock.json", "pnpm-lock.yaml", "uv.lock", "poetry.lock", "Gemfile.lock", "composer.lock", "mix.lock", "pubspec.lock"}:
            lockfiles.append(path)
    return {
        "manifests": manifests,
        "lockfiles": lockfiles,
        "manifest_contents": {
            path: files.get(path, "")[:3000]
            for path in manifests
            if path in files
        },
    }


def _is_additive_dependency_change(
    boundary_files: list[str],
    plan: "ImplementationPlan",
    project_root: Path,
) -> bool:
    """判断依赖边界变更是否仅为纯增量（只新增依赖，不修改已有依赖）。

    对每个 boundary_file，对比当前工作区内容与计划中的新内容：
    - 仅新增依赖条目 → True
    - 修改已有版本号、删除条目或变更非依赖配置 → False
    """
    if not boundary_files:
        return True

    plan_files: dict[str, dict] = {
        str(f.get("path", "")): f
        for f in (plan.files if hasattr(plan, "files") else plan.get("files", []))
    }

    for bf in boundary_files:
        plan_entry = plan_files.get(bf)
        if not plan_entry:
            continue
        action = plan_entry.get("action", "")
        new_content = plan_entry.get("content", "")
        current_path = project_root / bf

        if action == "create":
            # 全新创建清单文件 → 纯增量
            continue
        if action == "delete":
            # 删除清单文件 → 非纯增量
            return False
        if action == "update" and current_path.is_file():
            old_content = current_path.read_text(errors="replace")
            if _has_non_additive_changes(old_content, new_content, bf):
                return False

    return True


def _has_non_additive_changes(old: str, new: str, file_name: str) -> bool:
    """检查两个版本之间是否有非增量变更（修改或删除已有条目）。"""
    if file_name == "package.json":
        return _json_non_additive(old, new, "dependencies", "devDependencies")
    if file_name in ("pyproject.toml", "Cargo.toml"):
        return _toml_non_additive(old, new)
    if file_name == "go.mod":
        return _gomod_non_additive(old, new)
    # 通用策略：如果旧内容完全包含在新内容中（作为子串），视为增量
    return old.strip() not in new.strip()


def _json_non_additive(old: str, new: str, *dep_keys: str) -> bool:
    """检查 JSON 清单文件是否有非增量变更。"""
    try:
        old_obj = json.loads(old)
        new_obj = json.loads(new)
    except (json.JSONDecodeError, ValueError):
        return False
    for key in dep_keys:
        old_deps = old_obj.get(key, {})
        new_deps = new_obj.get(key, {})
        if not isinstance(old_deps, dict) or not isinstance(new_deps, dict):
            continue
        # 检查是否有已有依赖被修改或删除
        for dep_name, old_version in old_deps.items():
            new_version = new_deps.get(dep_name)
            if new_version is None:
                return True  # 删除
            if str(new_version) != str(old_version):
                return True  # 修改版本
    return False


def _toml_non_additive(old: str, new: str) -> bool:
    """检查 TOML 清单文件是否有非增量变更。"""
    # 简化的 TOML 依赖检查：提取 dependencies 段做行级对比
    old_deps = _extract_toml_deps(old)
    new_deps = _extract_toml_deps(new)
    if old_deps is None or new_deps is None:
        return False
    for dep_name, old_ver in old_deps.items():
        new_ver = new_deps.get(dep_name)
        if new_ver is None:
            return True
        if new_ver != old_ver:
            return True
    return False


def _extract_toml_deps(content: str) -> dict[str, str] | None:
    """从 TOML 内容中提取 dependencies 段。"""
    try:
        import tomllib
    except ImportError:
        try:
            import tomli as tomllib
        except ImportError:
            return None
    try:
        parsed = tomllib.loads(content)
    except Exception:
        return None
    deps: dict[str, str] = {}
    for section in ("dependencies", "project.dependencies", "tool.poetry.dependencies"):
        parts = section.split(".")
        obj = parsed
        for part in parts:
            if isinstance(obj, dict):
                obj = obj.get(part)
            else:
                obj = None
                break
        if isinstance(obj, dict):
            for k, v in obj.items():
                deps[k] = str(v)
    return deps


def _gomod_non_additive(old: str, new: str) -> bool:
    """检查 go.mod 文件是否有非增量变更。"""
    old_requires = _parse_gomod_require(old)
    new_requires = _parse_gomod_require(new)
    for dep, old_ver in old_requires.items():
        new_ver = new_requires.get(dep)
        if new_ver is None:
            return True
        if new_ver != old_ver:
            return True
    return False


def _parse_gomod_require(content: str) -> dict[str, str]:
    """从 go.mod 中解析 require 块。"""
    result: dict[str, str] = {}
    in_require_block = False
    for line in content.splitlines():
        stripped = line.strip()
        if stripped.startswith("require ("):
            in_require_block = True
            continue
        if in_require_block:
            if stripped == ")":
                in_require_block = False
                continue
            parts = stripped.split()
            if len(parts) >= 2:
                result[parts[0]] = parts[1]
        elif stripped.startswith("require ") and not stripped.startswith("require ("):
            parts = stripped.split()
            if len(parts) >= 3:
                result[parts[1]] = parts[2]
    return result


async def review_and_validate_plan_contract_boundaries(
    db: Session,
    project: Project,
    scope: DesignScope,
    plan: ImplementationPlan,
    client: OpenAICompatibleClient,
    repository_context: str,
) -> None:
    plan.boundary_decisions = []
    issues = collect_plan_boundary_issues(db, project, scope, plan)
    if issues.hard_problems:
        raise_task_boundary_violation(issues.hard_problems)
    plan.boundary_decisions = await assess_task_boundary_candidates(
        project,
        scope,
        plan,
        issues.review_candidates,
        client,
        repository_context,
    )
    validate_plan_contract_boundaries(db, project, scope, plan)


def validate_project_structure(paths: list[Path]) -> None:
    implementation_files = [
        path
        for path in paths
        if path.name not in ROOT_ORGANIZATION_FILES and not path.name.startswith(".")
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


def parse_command(command: str) -> list[CommandStep]:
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
        if argv[0] in UNSUPPORTED_SHELL_BUILTINS:
            raise ValueError(
                f"命令依赖无法持久化的 Shell 内建操作：{argv[0]}；"
                "请改为直接调用可执行程序并显式传递参数"
            )
        if argv[0] in FORBIDDEN_COMMANDS or any(part in FORBIDDEN_COMMANDS for part in argv):
            raise ValueError(f"命令包含被禁止的操作：{command}")
        steps.append(CommandStep(argv=argv))
    return steps


async def extract_dependency_baseline(
    db: Session,
    project: Project,
    root: Path,
    client: OpenAICompatibleClient,
) -> dict[str, Any]:
    """使用 LLM 从仓库上下文提取依赖基线信息。"""
    repo = scan_repository(root, max_files=500)
    # 补充 scan_repository 可能遗漏的锁文件和清单文件内容
    extra_manifest_names = {
        "uv.lock",
        "package-lock.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "poetry.lock",
        "Cargo.lock",
        "Gemfile.lock",
        "composer.lock",
        "mix.lock",
        "pubspec.lock",
        "go.sum",
        "Pipfile",
        "Pipfile.lock",
        "requirements.txt",
        "gradle.lockfile",
        "Podfile",
        "Podfile.lock",
        "settings.gradle",
        "settings.gradle.kts",
        "build.gradle",
        "build.gradle.kts",
        ".gitmodules",
        "Chart.yaml",
        "compose.yaml",
        "compose.yml",
        "Dockerfile",
        "Package.resolved",
        "Package.swift",
        "Directory.Packages.props",
    }
    max_bytes = 100_000
    for current, dirs, names in os.walk(root):
        dirs[:] = sorted(name for name in dirs if name not in IGNORED_DEPENDENCY_DIRS and name not in {
            ".git", ".DS_Store", ".venv", "node_modules", "dist", "build",
            "coverage", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
        })
        for name in sorted(names):
            if name in extra_manifest_names:
                path = Path(current) / name
                relative = path.relative_to(root).as_posix()
                if relative not in repo["manifests"]:
                    try:
                        size = path.stat().st_size
                        if size <= max_bytes:
                            repo["manifests"][relative] = path.read_text(errors="replace")[:max_bytes]
                    except OSError:
                        pass
    language = ui_language_name()
    prompt = DEPENDENCY_BASELINE_EXTRACTION_PROMPT.format(
        repository=json.dumps(repo, ensure_ascii=False),
        language=language,
    )
    response_text = await client.complete_text(
        system=PRODUCT_DESIGNER.format(language=language),
        prompt=prompt,
        max_tokens=4096,
    )
    try:
        from app.services.llm import extract_json as _extract_json
        baseline = _extract_json(response_text)
    except Exception:
        baseline = json.loads(response_text)
    return baseline


GO_PLACEHOLDER_MODULES = (
    "github.com/your-org/",
    "github.com/your-username/",
    "gitlab.com/your-org/",
    "example.com/",
)
IGNORED_DEPENDENCY_DIRS = {
    ".git",
    ".autodemand",
    ".dart_tool",
    ".gradle",
    ".idea",
    ".pytest_cache",
    ".venv",
    "Pods",
    "target",
    "vendor",
    "node_modules",
    "dist",
    "build",
}
# DEPRECATED: 此硬编码清单将在 Task 3 中被 LLM 驱动的基线提取取代。
# 当前仍由 validate_dependency_references 使用，请勿删除。
DEPENDENCY_MANIFEST_NAMES = {
    ".gitmodules",
    "build.gradle",
    "build.gradle.kts",
    "Cargo.lock",
    "Cargo.toml",
    "Chart.yaml",
    "composer.json",
    "composer.lock",
    "compose.yaml",
    "compose.yml",
    "Directory.Packages.props",
    "Dockerfile",
    "Gemfile",
    "Gemfile.lock",
    "go.mod",
    "go.sum",
    "gradle.properties",
    "gradle.lockfile",
    "mix.exs",
    "mix.lock",
    "Package.resolved",
    "Package.swift",
    "package-lock.json",
    "package.json",
    "Pipfile",
    "Pipfile.lock",
    "Podfile",
    "Podfile.lock",
    "pom.xml",
    "pubspec.lock",
    "pubspec.yaml",
    "pyproject.toml",
    "requirements.txt",
    "settings.gradle",
    "settings.gradle.kts",
    "uv.lock",
    "yarn.lock",
}
PLACEHOLDER_DEPENDENCY_PATTERNS = (
    re.compile(
        r"(?i)(?:github|gitlab|bitbucket)\.com[/:]"
        r"(?:your[-_](?:org|organization|username|company|account)|"
        r"example|changeme)(?:[/:\s\"']|$)"
    ),
    re.compile(r"(?i)@(?:your[-_](?:org|scope|company)|example)/"),
    re.compile(r"(?i)(?:https?|git\+https?|ssh)://example\.com(?:[/:\s\"']|$)"),
    re.compile(
        r"(?i)(?:ghcr\.io|registry\.gitlab\.com|docker\.io)/"
        r"(?:your[-_](?:org|organization|username|company|account)|"
        r"example|changeme)(?:[/:\s\"']|$)"
    ),
)
EMBEDDED_CREDENTIAL_PATTERN = re.compile(r"(?i)(?:https?|git\+https?)://[^/\s:@]+:[^/\s@]+@")
REMOTE_AUTH_FAILURE_PATTERNS = (
    "could not read username",
    "authentication failed",
    "authentication required",
    "terminal prompts disabled",
    "permission denied (publickey",
    "repository not found",
    "could not read from remote repository",
    "credentials not found",
    "no credentials",
)
DEPENDENCY_RESOLVER_EXECUTABLES = {
    "bundle",
    "cargo",
    "composer",
    "dart",
    "docker",
    "dotnet",
    "flutter",
    "gem",
    "git",
    "go",
    "gradle",
    "gradlew",
    "make",
    "mvn",
    "mvnw",
    "mix",
    "npm",
    "npx",
    "pip",
    "pip3",
    "pdm",
    "pnpm",
    "pod",
    "poetry",
    "python",
    "python3",
    "swift",
    "terraform",
    "uv",
    "xcodebuild",
    "yarn",
}

# Package manager to lockfile mapping for baseline detection.
PM_LOCKFILE_MAP: dict[str, list[str]] = {
    "npm": ["package-lock.json"],
    "pnpm": ["pnpm-lock.yaml"],
    "yarn": ["yarn.lock"],
    "uv": ["uv.lock"],
    "pip": ["requirements.txt"],
    "poetry": ["poetry.lock"],
    "pdm": ["pdm.lock"],
    "cargo": ["Cargo.lock"],
    "go": ["go.sum"],
    "composer": ["composer.lock"],
    "bundle": ["Gemfile.lock"],
    "mix": ["mix.lock"],
    "gradle": ["gradle.lockfile"],
    "mvn": [],
    "dart": ["pubspec.lock"],
    "flutter": ["pubspec.lock"],
    "dotnet": [],
    "swift": ["Package.resolved"],
    "pod": ["Podfile.lock"],
}

# Manifest file to package manager mapping.
MANIFEST_PM_MAP: dict[str, str] = {
    "package.json": "npm",
    "pyproject.toml": "uv",
    "Cargo.toml": "cargo",
    "go.mod": "go",
    "composer.json": "composer",
    "Gemfile": "bundle",
    "mix.exs": "mix",
    "build.gradle": "gradle",
    "build.gradle.kts": "gradle",
    "pom.xml": "mvn",
    "pubspec.yaml": "dart",
    "Package.swift": "swift",
    "Podfile": "pod",
    "Pipfile": "pip",
}


def build_dependency_baseline(project_root: Path) -> dict[str, Any]:
    """从项目根目录检测包管理器和锁文件，构建依赖基线。"""
    baseline: dict[str, Any] = {
        "package_manager": "",
        "has_lockfile": False,
        "lockfiles": [],
        "manifests": [],
    }
    if not project_root.is_dir():
        return baseline

    root_files = {f.name: f for f in project_root.iterdir() if f.is_file()}

    # Detect package manager from manifests
    for manifest_name, pm in MANIFEST_PM_MAP.items():
        if manifest_name in root_files:
            baseline["manifests"].append(manifest_name)
            if not baseline["package_manager"]:
                baseline["package_manager"] = pm

    # Check for lockfiles
    for pm, lockfiles in PM_LOCKFILE_MAP.items():
        for lf in lockfiles:
            if lf in root_files:
                baseline["lockfiles"].append(lf)
                baseline["has_lockfile"] = True
                if not baseline["package_manager"]:
                    baseline["package_manager"] = pm
                break

    # Detect pnpm specifically via pnpm-lock.yaml
    if "pnpm-lock.yaml" in root_files:
        baseline["package_manager"] = "pnpm"
    elif "yarn.lock" in root_files and baseline["package_manager"] == "npm":
        baseline["package_manager"] = "yarn"

    # Detect language version from common version files
    for version_file in [".python-version", ".nvmrc", ".node-version", ".ruby-version"]:
        if version_file in root_files:
            try:
                version = root_files[version_file].read_text().strip()
                baseline.setdefault("language_versions", {})[
                    version_file.lstrip(".")
                ] = version
            except Exception:
                pass

    return baseline


def validate_go_module_imports(root: Path) -> None:
    go_mod = root / "go.mod"
    if not go_mod.is_file():
        return
    module_match = re.search(
        r"(?m)^module\s+(\S+)\s*$",
        go_mod.read_text(errors="replace"),
    )
    if not module_match:
        return
    module = module_match.group(1)
    problems: list[str] = []
    if module.startswith(GO_PLACEHOLDER_MODULES):
        problems.append(f"go.mod 使用了占位 module：{module}")
    short_module = module.rsplit("/", 1)[-1]
    import_pattern = re.compile(r'["`]([^"`\s]+)["`]')
    for source in root.rglob("*.go"):
        if any(part in IGNORED_DEPENDENCY_DIRS for part in source.parts):
            continue
        content = source.read_text(errors="replace")
        for imported in import_pattern.findall(content):
            if imported.startswith(GO_PLACEHOLDER_MODULES):
                problems.append(f"{source.relative_to(root)} 使用了占位 import：{imported}")
                continue
            if imported.startswith(f"{module}/"):
                local_path = root / imported.removeprefix(f"{module}/")
                if not local_path.exists():
                    problems.append(
                        f"{source.relative_to(root)} 的本地 import 无对应目录：{imported}"
                    )
            elif (
                "/" in imported
                and imported.startswith(f"{short_module}/")
                and module != short_module
            ):
                problems.append(
                    f"{source.relative_to(root)} 混用了 module 前缀：{imported}，"
                    f"应以 {module}/ 开头"
                )
    if problems:
        raise CommandExecutionError(
            {
                "exit_code": 126,
                "output": "\n".join(dict.fromkeys(problems)),
                "exception_type": "GoModuleImportMismatch",
                "message": (
                    "Go module 与项目内部 import 不一致；"
                    "必须先修复 go.mod 或源码 import，禁止尝试访问 GitHub 凭据"
                ),
            }
        )


# DEPRECATED: 此函数将在 Task 3 中被 extract_dependency_baseline 取代。
# 当前仍由 validate_dependency_references 使用，请勿删除。
def dependency_manifest_files(root: Path) -> list[Path]:
    manifests: list[Path] = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(root)
        if any(part in IGNORED_DEPENDENCY_DIRS for part in relative.parts):
            continue
        if (
            path.name in DEPENDENCY_MANIFEST_NAMES
            or (path.name.startswith("requirements") and path.suffix in {".in", ".txt"})
            or path.suffix == ".tf"
        ):
            manifests.append(path)
    return manifests


def validate_dependency_references(root: Path) -> None:
    problems: list[str] = []
    for manifest in dependency_manifest_files(root):
        if manifest.stat().st_size > 2_000_000:
            continue
        content = manifest.read_text(errors="replace")
        relative = manifest.relative_to(root)
        for pattern in PLACEHOLDER_DEPENDENCY_PATTERNS:
            match = pattern.search(content)
            if match:
                problems.append(f"{relative} 包含占位依赖或仓库引用：{match.group(0).strip()}")
        if EMBEDDED_CREDENTIAL_PATTERN.search(content):
            problems.append(f"{relative} 在远程地址中嵌入了用户名或凭据")
    if problems:
        raise CommandExecutionError(
            {
                "exit_code": 126,
                "output": "\n".join(dict.fromkeys(problems)),
                "exception_type": "DependencyReferenceMismatch",
                "message": (
                    "依赖清单包含占位仓库、占位包名或明文凭据；"
                    "必须先修复为真实的本地模块或合法依赖，系统不会请求宿主机凭据"
                ),
            }
        )


def git_command_accesses_remote(argv: list[str]) -> bool:
    if len(argv) < 2 or Path(argv[0]).name != "git":
        return False
    if argv[1] in {"clone", "fetch", "ls-remote", "pull", "push"}:
        return True
    if argv[1:3] in (
        ["lfs", "fetch"],
        ["lfs", "pull"],
        ["lfs", "push"],
        ["remote", "update"],
        ["submodule", "update"],
    ):
        return True
    return False


def command_may_resolve_dependencies(argv: list[str]) -> bool:
    executable = Path(argv[0]).name.removeprefix("./")
    if executable not in DEPENDENCY_RESOLVER_EXECUTABLES:
        return False
    if executable in {"python", "python3"}:
        return len(argv) > 2 and argv[1:3] == ["-m", "pip"]
    if executable == "git":
        return git_command_accesses_remote(argv)
    return True


def remote_auth_failure(output: str) -> bool:
    normalized = output.lower()
    return any(pattern in normalized for pattern in REMOTE_AUTH_FAILURE_PATTERNS)


def validate_command(command: str) -> list[CommandStep]:
    steps = parse_command(command)
    risk, reason = classify_command(command)
    if risk != "safe":
        raise ValueError(reason)
    return steps


def command_hash(command: str) -> str:
    return hashlib.sha256(command.strip().encode()).hexdigest()


def _paths_are_project_relative(argv: list[str]) -> bool:
    operands = [part for part in argv[1:] if not part.startswith("-")]
    return bool(operands) and all(
        not Path(part).is_absolute() and ".." not in Path(part).parts for part in operands
    )


def classify_command(command: str, *, dependency_baseline: dict[str, Any] | None = None) -> tuple[str, str]:
    try:
        steps = parse_command(command)
    except ValueError as exc:
        return "forbidden", str(exc)
    executable_steps = [step.argv for step in steps if step.argv[0] != "cd"]
    if not executable_steps:
        return "safe", "仅切换项目内工作目录"
    baseline_pm = (dependency_baseline or {}).get("package_manager", "")
    baseline_has_lockfile = (dependency_baseline or {}).get("has_lockfile", False)
    for argv in executable_steps:
        executable = argv[0]
        normalized = " ".join(argv).lower()
        if executable in FORBIDDEN_COMMANDS:
            return "forbidden", f"命令 {executable} 永久禁止执行"
        if (
            ("alembic" in argv and any(part in {"upgrade", "downgrade"} for part in argv))
            or ("manage.py" in argv and "migrate" in argv)
            or any(
                token in normalized
                for token in ("prisma migrate", "drizzle-kit migrate", "sequelize db:migrate")
            )
        ):
            return "approval_required", "命令会执行数据库结构迁移"
        if executable in {"curl", "wget"}:
            return "approval_required", "命令会从网络下载内容"
        if executable in {"rm", "chmod"}:
            if not _paths_are_project_relative(argv):
                return "forbidden", "文件操作超出项目目录或影响范围不明确"
            return "approval_required", "命令会删除文件或修改文件权限"
        if (
            executable == "git"
            and len(argv) > 1
            and argv[1]
            in {
                "clean",
                "reset",
                "checkout",
                "restore",
                "rebase",
            }
        ):
            return "approval_required", "命令可能覆盖或删除 Git 工作区内容"
        if executable == "git" and git_command_accesses_remote(argv):
            return "approval_required", "命令会访问远程 Git 仓库，可能需要外部认证"
        if executable == "brew":
            return "approval_required", "命令会修改宿主机工具安装"
        if executable in {"pip", "pip3"} and "install" in argv:
            return "approval_required", "命令会安装或升级 Python 依赖"
        if executable in {"npm", "pnpm"}:
            if argv[1:2] in (["ci"], ["test"], ["run"], ["exec"]):
                continue
            if argv[1:2] == ["install"] and any(
                part in {"--frozen-lockfile", "--offline"} for part in argv
            ):
                continue
            if dependency_baseline and baseline_pm == executable and baseline_has_lockfile:
                continue
            return "approval_required", "命令会新增、升级或联网解析依赖"
        if executable == "uv":
            if argv[1:2] in (["run"], ["sync"]) and "add" not in argv:
                continue
            if dependency_baseline and baseline_pm == "uv":
                continue
            return "approval_required", "命令会修改或安装 Python 依赖"
        if executable == "flutter":
            if argv[1:3] == ["pub", "get"] or argv[1:2] in (
                ["test"],
                ["analyze"],
                ["build"],
            ):
                continue
            return "approval_required", "命令会修改 Flutter 依赖或宿主环境"
        if executable == "dart":
            if argv[1:3] == ["pub", "get"] or argv[1:2] in (
                ["analyze"],
                ["test"],
                ["format"],
            ):
                continue
            return "approval_required", "命令会修改 Dart 依赖或宿主环境"
        if executable in {"npx"}:
            return "approval_required", "命令可能联网下载并执行软件包"
        if executable not in KNOWN_SAFE_COMMANDS:
            if dependency_baseline and executable in DEPENDENCY_RESOLVER_EXECUTABLES and baseline_pm == executable:
                return "safe", "命令使用项目依赖基线中声明的包管理器，验证命令安全"
            return "approval_required", "未知命令需要用户确认其影响范围"
    return "safe", "命令仅在隔离项目工作区内执行验证或恢复锁定依赖"


async def recommend_validation_strategy(
    dependency_baseline: dict[str, Any],
    task_scope: dict[str, Any],
    client: OpenAICompatibleClient,
) -> ValidationStrategyRecommendation:
    """使用 LLM 根据依赖基线推荐验证命令策略。"""
    result = await client.complete_json(
        system=PRODUCT_DESIGNER.format(language=ui_language_name()),
        prompt=VALIDATION_STRATEGY_PROMPT.format(
            baseline=json.dumps(dependency_baseline, ensure_ascii=False),
            scope=json.dumps(task_scope, ensure_ascii=False),
        ),
        schema=ValidationStrategyRecommendation,
    )
    return result


async def assess_command_risks(
    db: Session,
    project: Project,
    commands: list[str],
    *,
    dependency_baseline: dict[str, Any] | None = None,
) -> list[CommandRiskDecision]:
    if not commands:
        return []
    hard_decisions: dict[str, CommandRiskDecision] = {}
    assessable: list[str] = []
    for command in commands:
        risk, reason = classify_command(command, dependency_baseline=dependency_baseline)
        if risk == "forbidden":
            hard_decisions[command] = CommandRiskDecision(
                command=command,
                risk="forbidden",
                reason=reason,
                impact="命令无法在受控项目工作区内安全执行",
            )
        else:
            assessable.append(command)
    model_decisions: dict[str, CommandRiskDecision] = {}
    if assessable:
        try:
            client = OpenAICompatibleClient(active_provider(db))
            language = ui_language_name()
            assessment = await client.complete_json(
                system=PRODUCT_DESIGNER.format(language=language),
                prompt=COMMAND_RISK_ASSESSMENT_PROMPT.format(
                    commands=json.dumps(assessable, ensure_ascii=False),
                    project_path=project.path,
                    language=language,
                ),
                schema=CommandRiskAssessment,
            )
            if [item.command for item in assessment.decisions] != assessable:
                raise ValueError("模型没有按原顺序返回全部命令")
            model_decisions = {item.command: item for item in assessment.decisions}
        except Exception:
            for command in assessable:
                risk, reason = classify_command(command, dependency_baseline=dependency_baseline)
                model_decisions[command] = CommandRiskDecision(
                    command=command,
                    risk=risk if risk != "forbidden" else "approval_required",
                    reason=reason,
                    impact=(
                        "模型风险评估不可用，按本地保守策略处理"
                        if risk == "approval_required"
                        else ""
                    ),
                )
    return [
        hard_decisions.get(command)
        or model_decisions.get(command)
        or CommandRiskDecision(
            command=command,
            risk="approval_required",
            reason="无法确定命令风险，需要用户确认",
            impact="未知",
        )
        for command in commands
    ]


def merge_repair_into_plan(
    plan: ImplementationPlan,
    repair: ImplementationRepairPlan,
) -> ImplementationPlan:
    files_by_path = {str(item["path"]): dict(item) for item in plan.files}
    for item in repair.files:
        files_by_path[str(item["path"])] = dict(item)
    merged = ImplementationPlan(
        title=plan.title,
        summary=plan.summary,
        files=list(files_by_path.values()),
        validation=plan.validation,
        owned_paths=list(plan.owned_paths),
        contract_changes=sorted(
            set(plan.contract_changes)
            | {str(item["path"]) for item in repair.files if is_contract_path(str(item["path"]))}
        ),
        provides=list(plan.provides),
        requires=list(plan.requires),
        capability_refs=list(plan.capability_refs),
    )
    merged.owned_paths = sorted(set(merged.owned_paths) | set(infer_owned_paths(merged)))
    return merged


def repair_history(db: Session, run_id: str) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(ImplementationRepairRound)
        .where(ImplementationRepairRound.implementation_id == run_id)
        .order_by(ImplementationRepairRound.round_number)
    ).all()
    return [
        {
            "round": row.round_number,
            "diagnosis": row.diagnosis,
            "plan": row.plan,
            "failure": row.failure,
            "status": row.status,
        }
        for row in rows
    ]


def rejected_commands(db: Session, run_id: str) -> list[str]:
    return list(
        db.scalars(
            select(ImplementationCommandApproval.command).where(
                ImplementationCommandApproval.implementation_id == run_id,
                ImplementationCommandApproval.status == "rejected",
            )
        ).all()
    )


async def assemble_implementation_recovery_context(
    db: Session,
    project: Project,
    provider: Any,
    client: OpenAICompatibleClient,
    *,
    task: str,
    run: ImplementationRun,
    repository_root: Path,
    failure: dict[str, Any] | None = None,
    evidence: dict[str, Any] | None = None,
) -> str:
    return await TaskContextAssembler(
        db,
        project,
        provider,
        client=client,
    ).assemble(
        task=task,
        fixed_prompt_tokens=5000,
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
                "当前实现计划",
                run.plan,
                [f"implementation:{run.id}"],
                100,
            ),
            ContextSection(
                "test_output",
                "当前失败",
                failure or run.last_failure or {},
                [f"implementation:{run.id}:failure"],
                100,
            ),
            ContextSection(
                "repair_history",
                "历史修复",
                repair_history(db, run.id),
                [f"implementation:{run.id}:repairs"],
                80,
            ),
            ContextSection(
                "code",
                "结构化诊断证据",
                evidence or {},
                [f"implementation:{run.id}:evidence"],
                95,
            ),
        ],
    )


def failure_signature(failure: dict[str, Any] | None) -> str:
    if not failure:
        return ""
    payload = {
        "stage": failure.get("stage"),
        "failed_command": failure.get("failed_command"),
        "failed_command_index": failure.get("failed_command_index"),
        "exception_type": failure.get("exception_type"),
        "missing_executable": failure.get("missing_executable"),
    }
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)


def reset_repair_cycle(run: ImplementationRun) -> None:
    run.repair_attempts = 0
    run.cumulative_repairs = []
    run.solution_options = []
    run.selected_solution = None


async def refresh_stale_implementation_plan(
    db: Session,
    project: Project,
    scope: DesignScope,
    run: ImplementationRun,
) -> bool:
    contract = ensure_project_contract(db, project)
    source_commit_sha = current_commit(Path(project.path))
    if not run.planned_commit_sha and not run.contract_fingerprint:
        try:
            active_provider(db)
        except Exception:
            run.planned_commit_sha = source_commit_sha
            run.contract_fingerprint = contract.fingerprint
            run.plan_fingerprint = plan_fingerprint(run.plan)
            return False
    if (
        run.planned_commit_sha == source_commit_sha
        and run.contract_fingerprint == contract.fingerprint
    ):
        return False
    plan, contract_fingerprint, planned_commit_sha = await generate_implementation_plan(
        db,
        project,
        scope,
        (
            "此前任务已经改变仓库或项目契约。请基于当前 HEAD 重新生成最小计划，"
            "重新核验所有 imports、公共类型、接口、依赖和文件所有权；"
            "不得沿用旧计划中的路径或签名假设。"
        ),
    )
    for approval in db.scalars(
        select(ImplementationCommandApproval).where(
            ImplementationCommandApproval.implementation_id == run.id,
            ImplementationCommandApproval.status.in_(["pending", "approved"]),
        )
    ).all():
        approval.status = "stale"
    run.plan = plan.model_dump()
    run.planned_commit_sha = planned_commit_sha
    run.contract_fingerprint = contract_fingerprint
    run.plan_fingerprint = plan_fingerprint(plan)
    run.last_failure = None
    reset_repair_cycle(run)
    return True


async def generate_revised_command(
    db: Session,
    run: ImplementationRun,
    approval: ImplementationCommandApproval,
    suggestion: str,
) -> RepairCommand:
    project = db.get(Project, run.project_id)
    if not project:
        raise ValueError("未找到实现任务所属项目")
    provider = active_provider(db)
    client = OpenAICompatibleClient(provider)
    language = ui_language_name()
    context = await assemble_implementation_recovery_context(
        db,
        project,
        provider,
        client,
        task="修订组件命令",
        run=run,
        repository_root=Path(project.path),
    )
    return await client.complete_json(
        system=PRODUCT_DESIGNER.format(language=language),
        prompt=COMMAND_REVISION_PROMPT.format(
            command=approval.command,
            reason=approval.reason,
            impact=approval.impact,
            failure=context,
            plan="已包含在任务上下文中。",
            history="已包含在任务上下文中。",
            suggestion=suggestion,
            language=language,
        ),
        schema=RepairCommand,
    )


async def generate_repair_plan(
    db: Session,
    project: Project,
    run: ImplementationRun,
    failure: dict[str, Any],
) -> ImplementationRepairPlan:
    provider = active_provider(db)
    client = OpenAICompatibleClient(provider)
    language = ui_language_name()
    repository_root = Path(str(failure.get("_repository_root") or project.path))
    evidence = failure.get("_evidence") or {}
    strategy = str(failure.get("_strategy") or "trace_symbol_reference_closure")
    forbidden_fingerprints = failure.get("_forbidden_fingerprints") or []
    context = await assemble_implementation_recovery_context(
        db,
        project,
        provider,
        client,
        task="诊断并修复组件失败",
        run=run,
        repository_root=repository_root,
        failure=failure,
        evidence=evidence,
    )
    return await client.complete_json(
        system=PRODUCT_DESIGNER.format(language=language),
        prompt=IMPLEMENTATION_REPAIR_PROMPT.format(
            project=json.dumps(
                {
                    "name": project.name,
                    "goal": project.goal,
                    "description": project.description,
                },
                ensure_ascii=False,
            ),
            plan=context,
            repository="已包含在任务上下文中。",
            failure="已包含在任务上下文中。",
            history="已包含在任务上下文中。",
            rejected_commands=json.dumps(
                rejected_commands(db, run.id),
                ensure_ascii=False,
            ),
            evidence="已包含在任务上下文中。",
            strategy=strategy,
            forbidden_fingerprints=json.dumps(forbidden_fingerprints),
            language=language,
        ),
        schema=ImplementationRepairPlan,
    )


async def generate_valid_repair_plan(
    db: Session,
    project: Project,
    run: ImplementationRun,
    failure: dict[str, Any],
    repository_root: Path,
    evidence: dict[str, Any],
    strategy: str,
    forbidden_fingerprints: list[str],
    *,
    attempts: int = 3,
) -> tuple[ImplementationRepairPlan, list[CommandRiskDecision]]:
    validation_errors: list[str] = []
    for _ in range(attempts):
        feedback = dict(failure)
        if validation_errors:
            feedback["invalid_repair_plan_errors"] = validation_errors
            feedback["repair_plan_instruction"] = (
                "上一份修复计划无法被安全执行。请不要重复这些命令，"
                "改用独立、受支持的命令或纯文件修改。"
            )
        feedback["_repository_root"] = str(repository_root)
        feedback["_evidence"] = evidence
        feedback["_strategy"] = strategy
        feedback["_forbidden_fingerprints"] = forbidden_fingerprints
        repair = await generate_repair_plan(db, project, run, feedback)
        try:
            validate_repair_plan(repair)
            semantic_problems = validate_plan_against_evidence(
                {
                    "files": repair.files,
                    "diagnosis": repair.evidence,
                    "capability_changes": [],
                },
                evidence,
            )
            if semantic_problems:
                raise ValueError("；".join(semantic_problems))
            candidate_fingerprint = evidence_patch_fingerprint(
                {"files": repair.files, "capability_changes": []}
            )
            if candidate_fingerprint in forbidden_fingerprints:
                raise ValueError("模型返回了已失败的重复补丁")
            decisions = await assess_command_risks(
                db,
                project,
                [item.command for item in repair.commands],
                dependency_baseline=build_dependency_baseline(repository_root),
            )
            forbidden = [item for item in decisions if item.risk == "forbidden"]
            if forbidden:
                raise ValueError("；".join(f"{item.command}：{item.reason}" for item in forbidden))
            return repair, decisions
        except ValueError as exc:
            validation_errors.append(str(exc))
    raise ValueError(
        "模型连续生成了无法安全执行的修复计划：" + "；".join(validation_errors[-attempts:])
    )


async def generate_solution_options(
    db: Session,
    project: Project,
    run: ImplementationRun,
    failure: dict[str, Any],
    repository_root: Path,
) -> ImplementationSolutionOptions:
    provider = active_provider(db)
    client = OpenAICompatibleClient(provider)
    language = ui_language_name()
    context = await assemble_implementation_recovery_context(
        db,
        project,
        provider,
        client,
        task="生成组件失败后续方案",
        run=run,
        repository_root=repository_root,
        failure=failure,
    )
    result = await client.complete_json(
        system=PRODUCT_DESIGNER.format(language=language),
        prompt=IMPLEMENTATION_SOLUTION_OPTIONS_PROMPT.format(
            repair_count=run.repair_attempts,
            project=json.dumps(
                {
                    "name": project.name,
                    "goal": project.goal,
                    "description": project.description,
                },
                ensure_ascii=False,
            ),
            plan=context,
            repository="已包含在任务上下文中。",
            failure="已包含在任务上下文中。",
            history="已包含在任务上下文中。",
            rejected_commands=json.dumps(
                rejected_commands(db, run.id),
                ensure_ascii=False,
            ),
            language=language,
        ),
        schema=ImplementationSolutionOptions,
    )
    identifiers = [option.id for option in result.options]
    if len(identifiers) != len(set(identifiers)):
        raise ValueError("候选修复方案包含重复 id")
    return result


def fallback_solution_options(
    failure: dict[str, Any],
    error: Exception | None = None,
) -> ImplementationSolutionOptions:
    detail = str(
        failure.get("message")
        or failure.get("command_output")
        or failure.get("output")
        or "自动修复计划无法安全执行"
    )
    if error:
        detail = f"{detail}；候选方案生成失败：{error}"
    return ImplementationSolutionOptions(
        summary="自动修复无法继续，请选择一个后续方向或输入自己的方案。",
        options=[
            {
                "id": "use_existing_environment",
                "title": "适配当前已有开发环境",
                "description": (
                    "不在任务中安装新的 SDK，调整实现与验证命令，"
                    "仅使用当前机器已存在的工具完成可验证部分。"
                ),
                "rationale": detail,
                "tradeoffs": ["可能需要缩小当前实现范围或调整技术路径"],
            },
            {
                "id": "prepare_toolchain_then_continue",
                "title": "先准备缺失工具链再继续",
                "description": (
                    "生成独立、可审核的工具安装步骤；用户批准并完成后，再恢复项目依赖和完整验证。"
                ),
                "rationale": "当前修复依赖缺失的 SDK、工具或宿主环境配置。",
                "tradeoffs": ["需要修改宿主开发环境", "相关命令必须逐条批准"],
            },
        ],
    )


async def generate_boundary_solution_options(
    db: Session,
    project: Project,
    scope: DesignScope,
    run: ImplementationRun,
    failure: dict[str, Any],
) -> ImplementationSolutionOptions:
    provider = active_provider(db)
    client = OpenAICompatibleClient(provider)
    context = await assemble_implementation_recovery_context(
        db,
        project,
        provider,
        client,
        task="处理组件任务边界冲突",
        run=run,
        repository_root=Path(project.path),
        failure=failure,
    )
    result = await client.complete_json(
        system=PRODUCT_DESIGNER.format(language=ui_language_name()),
        prompt=IMPLEMENTATION_BOUNDARY_OPTIONS_PROMPT.format(
            project=json.dumps(
                {
                    "name": project.name,
                    "goal": project.goal,
                    "description": project.description,
                },
                ensure_ascii=False,
            ),
            scope=json.dumps({"id": scope.id, "name": scope.name}, ensure_ascii=False),
            plan=context,
            failure="已包含在任务上下文中。",
            contract="已包含在任务上下文的机器接口清单中。",
            repository="已包含在任务上下文中。",
            language=ui_language_name(),
        ),
        schema=ImplementationSolutionOptions,
    )
    allowed = {
        "directed_repair",
        "retry_scoped",
        "upgrade_project",
        "upgrade_contract",
    }
    if any(option.action not in allowed for option in result.options):
        raise ValueError("模型返回了框架不支持的边界处理动作")
    recommended = str(failure.get("recommended_escalation") or "")
    if recommended and not any(option.action == recommended for option in result.options):
        raise ValueError("模型没有提供系统要求的升级方案")
    return result


def fallback_boundary_solution_options(
    failure: dict[str, Any],
) -> ImplementationSolutionOptions:
    detail = str(failure.get("output") or failure.get("message") or "当前计划需要跨越组件边界")
    if failure.get("boundary_kind") == "dependency":
        return ImplementationSolutionOptions(
            summary=(
                "当前计划需要安装依赖或改动项目全局环境，应交由全局环境准备任务"
                "统一、串行处理，避免各组件各自改动全局环境。"
            ),
            options=[
                {
                    "id": "provision_environment",
                    "title": "交由全局环境准备任务处理",
                    "description": (
                        "创建独立的全局环境准备任务，统一、串行地安装依赖并维护项目全局环境。"
                    ),
                    "rationale": detail,
                    "tradeoffs": ["依赖安装在项目级串行执行，当前组件会等待其完成后继续"],
                    "action": "provision_environment",
                    "instruction": (
                        "统一安装并锁定当前设计所需依赖，维护项目全局环境，"
                        "完成后原组件任务继续在干净环境中实现。"
                    ),
                },
                {
                    "id": "retry_scoped",
                    "title": "在当前组件边界内重试",
                    "description": "放弃依赖/全局环境改动，基于当前 HEAD 重新生成受限计划。",
                    "rationale": detail,
                    "tradeoffs": ["若组件确实需要新依赖，可能无法完成实现"],
                    "action": "retry_scoped",
                    "instruction": "仅使用项目已有依赖，不安装新依赖、不修改依赖清单或锁文件。",
                },
            ],
        )
    return ImplementationSolutionOptions(
        summary="当前修复超出了组件任务边界，请选择升级方式或重新生成受限计划。",
        options=[
            {
                "id": "retry_scoped",
                "title": "在当前组件边界内重试",
                "description": "放弃跨模块文件修改，基于当前 HEAD 重新生成受限计划。",
                "rationale": detail,
                "tradeoffs": ["可能无法解决需要修改公共契约的根因"],
                "action": "retry_scoped",
                "instruction": "仅修改当前组件拥有的文件，不修改其他模块或共享契约。",
            },
            {
                "id": "upgrade_project",
                "title": "升级为项目级任务",
                "description": "创建独立项目级任务，统一处理多个模块中的源码和配置。",
                "rationale": detail,
                "tradeoffs": ["任务影响范围更大，需要项目级完整验证"],
                "action": "upgrade_project",
                "instruction": (
                    "将当前失败升级为跨模块项目级修复，统一修改受影响模块并执行完整验证。"
                ),
            },
            {
                "id": "upgrade_contract",
                "title": "升级为项目契约任务",
                "description": "统一模块名、公共类型、接口、Schema、清单及全部消费者。",
                "rationale": detail,
                "tradeoffs": ["会使依赖旧契约的计划失效并重新生成"],
                "action": "upgrade_contract",
                "instruction": (
                    "创建项目契约修复任务，统一共享契约和所有消费者，"
                    "完成后重新生成依赖该契约的组件计划。"
                ),
            },
        ],
    )


async def require_boundary_solution(
    db: Session,
    project: Project,
    scope: DesignScope,
    run: ImplementationRun,
    job: Job,
    failure: dict[str, Any],
) -> None:
    try:
        solutions = await generate_boundary_solution_options(db, project, scope, run, failure)
    except Exception:
        solutions = fallback_boundary_solution_options(failure)
    run.solution_options = solutions.model_dump()["options"]
    run.selected_solution = None
    run.last_failure = failure
    run.status = JobStatus.interrupted
    run.stage = "waiting_solution"
    scope.status = DesignStatus.approved
    scope.implementation_status = "changes_pending"
    job.status = JobStatus.interrupted
    job.progress = 35
    job.error = None
    job.message = "当前修复需要升级任务边界，请选择处理方案"
    job.result = failure | {
        "run_id": run.id,
        "scope_id": scope.id,
        "preflight": "task_boundary_solution_required",
        "solution_summary": solutions.summary,
    }
    refresh_batch_status(db, run)
    refresh_dependent_jobs(db, run)
    db.commit()
    await publish_job(job)


async def require_user_solution(
    db: Session,
    project: Project,
    scope: DesignScope,
    run: ImplementationRun,
    job: Job,
    failure: dict[str, Any],
    repository_root: Path,
) -> None:
    try:
        solutions = await generate_solution_options(
            db,
            project,
            run,
            failure,
            repository_root,
        )
    except Exception as exc:
        solutions = fallback_solution_options(failure, exc)
    run.solution_options = solutions.model_dump()["options"]
    run.selected_solution = None
    run.last_failure = failure
    run.status = JobStatus.interrupted
    run.stage = "waiting_solution"
    scope.status = DesignStatus.approved
    job.status = JobStatus.interrupted
    job.progress = 75
    job.error = None
    job.message = "自动修复无法安全继续，请选择后续修复方案"
    job.result = failure | {
        "run_id": run.id,
        "scope_id": scope.id,
        "preflight": "user_solution_required",
        "solution_summary": solutions.summary,
    }
    refresh_batch_status(db, run)
    refresh_dependent_jobs(db, run)
    db.commit()
    await publish_job(job)
    raise UserSolutionRequired("请用户选择后续修复方案")


async def generate_directed_repair_plan(
    db: Session,
    project: Project,
    run: ImplementationRun,
    solution: dict[str, Any],
) -> ImplementationRepairPlan:
    provider = active_provider(db)
    client = OpenAICompatibleClient(provider)
    language = ui_language_name()
    context = await assemble_implementation_recovery_context(
        db,
        project,
        provider,
        client,
        task="按用户方案定向修复组件",
        run=run,
        repository_root=Path(project.path),
    )
    return await client.complete_json(
        system=PRODUCT_DESIGNER.format(language=language),
        prompt=IMPLEMENTATION_DIRECTED_REPAIR_PROMPT.format(
            project=json.dumps(
                {
                    "name": project.name,
                    "goal": project.goal,
                    "description": project.description,
                },
                ensure_ascii=False,
            ),
            plan=context,
            repository="已包含在任务上下文中。",
            failure="已包含在任务上下文中。",
            history="已包含在任务上下文中。",
            solution=json.dumps(solution, ensure_ascii=False),
            language=language,
        ),
        schema=ImplementationRepairPlan,
    )


def validate_repair_plan(repair: ImplementationRepairPlan) -> None:
    validate_plan(
        ImplementationPlan(
            summary=repair.diagnosis,
            files=repair.files,
        )
    )
    for item in repair.commands:
        risk, reason = classify_command(item.command)
        if risk == "forbidden":
            raise ValueError(f"修复命令永久禁止执行：{item.command}；{reason}")


def create_repair_round(
    db: Session,
    run: ImplementationRun,
    repair: ImplementationRepairPlan,
    failure: dict[str, Any],
    decisions: list[CommandRiskDecision] | None = None,
) -> tuple[ImplementationRepairRound, bool]:
    round_number = (
        db.scalar(
            select(func.max(ImplementationRepairRound.round_number)).where(
                ImplementationRepairRound.implementation_id == run.id
            )
        )
        or 0
    ) + 1
    row = ImplementationRepairRound(
        implementation_id=run.id,
        round_number=round_number,
        diagnosis=repair.diagnosis,
        plan=repair.model_dump(),
        failure=failure,
        status="generated",
    )
    db.add(row)
    db.flush()
    requires_approval = False
    decision_by_command = {item.command: item for item in (decisions or [])}
    for item in repair.commands:
        decision = decision_by_command.get(item.command)
        if not decision:
            risk, policy_reason = classify_command(item.command)
            decision = CommandRiskDecision(
                command=item.command,
                risk=risk,
                reason=policy_reason,
                impact="",
            )
        if decision.risk != "approval_required":
            continue
        requires_approval = True
        db.add(
            ImplementationCommandApproval(
                implementation_id=run.id,
                repair_round_id=row.id,
                command=item.command,
                command_hash=command_hash(item.command),
                reason=item.reason or decision.reason,
                impact=item.impact or decision.impact or decision.reason,
                risk=decision.risk,
                status="pending",
                source_commit_sha=run.planned_commit_sha,
                contract_fingerprint=run.contract_fingerprint,
                plan_fingerprint=plan_fingerprint(run.plan),
            )
        )
    run.repair_attempts += 1
    repairs = list(run.cumulative_repairs or [])
    repairs.append(repair.model_dump())
    run.cumulative_repairs = repairs
    run.plan = merge_repair_into_plan(
        ImplementationPlan.model_validate(run.plan),
        repair,
    ).model_dump()
    row.status = "waiting_approval" if requires_approval else "applied"
    return row, requires_approval


def pending_approvals(db: Session, run_id: str) -> list[ImplementationCommandApproval]:
    return list(
        db.scalars(
            select(ImplementationCommandApproval)
            .where(
                ImplementationCommandApproval.implementation_id == run_id,
                ImplementationCommandApproval.status == "pending",
            )
            .order_by(ImplementationCommandApproval.created_at)
        ).all()
    )


def approved_unexecuted_commands(
    db: Session,
    run_id: str,
) -> list[ImplementationCommandApproval]:
    return list(
        db.scalars(
            select(ImplementationCommandApproval)
            .where(
                ImplementationCommandApproval.implementation_id == run_id,
                ImplementationCommandApproval.status == "approved",
                ImplementationCommandApproval.executed_at.is_(None),
            )
            .order_by(ImplementationCommandApproval.created_at)
        ).all()
    )


async def prepare_plan_command_approvals(
    db: Session,
    project: Project,
    run: ImplementationRun,
) -> bool:
    plan = ImplementationPlan.model_validate(run.plan)
    safe_commands: list[str] = []
    requires_approval = False
    existing_hashes = set(
        db.scalars(
            select(ImplementationCommandApproval.command_hash).where(
                ImplementationCommandApproval.implementation_id == run.id
            )
        ).all()
    )
    commands = [item.command for item in plan.validation.commands]
    decisions = await assess_command_risks(
        db, project, commands,
        dependency_baseline=build_dependency_baseline(Path(project.path)),
    )
    for decision in decisions:
        command = decision.command
        if decision.risk == "forbidden":
            raise ValueError(decision.reason)
        if decision.risk == "safe":
            safe_commands.append(command)
            continue
        requires_approval = True
        digest = command_hash(command)
        if digest not in existing_hashes:
            db.add(
                ImplementationCommandApproval(
                    implementation_id=run.id,
                    command=command,
                    command_hash=digest,
                    reason=decision.reason,
                    impact=decision.impact or decision.reason,
                    risk="approval_required",
                    status="pending",
                    source_commit_sha=run.planned_commit_sha,
                    contract_fingerprint=run.contract_fingerprint,
                    plan_fingerprint=plan_fingerprint(run.plan),
                )
            )
            existing_hashes.add(digest)
    if len(safe_commands) != len(commands):
        plan.validation.commands = [
            item for item in plan.validation.commands if item.command in safe_commands
        ]
        run.plan = plan.model_dump()
    run.plan_fingerprint = plan_fingerprint(run.plan)
    for approval in db.scalars(
        select(ImplementationCommandApproval).where(
            ImplementationCommandApproval.implementation_id == run.id,
            ImplementationCommandApproval.status == "pending",
        )
    ).all():
        approval.source_commit_sha = current_commit(Path(project.path))
        approval.contract_fingerprint = run.contract_fingerprint
        approval.plan_fingerprint = run.plan_fingerprint
    if requires_approval:
        await auto_review_pending_commands(db, project, run)
        requires_approval = bool(pending_approvals(db, run.id))
    return requires_approval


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
        run.stage = "preparing"
        job.status = JobStatus.running
        job.progress = 5
        job.message = "正在准备项目工作区"
        job.result = {"run_id": run.id, "scope_id": scope.id}
        scope.implementation_status = "running"
        refresh_batch_status(db, run)
        db.commit()
        await publish_job(job)
        try:
            ensure_workspace_ready(Path(project.path).resolve(), run, scope, job)
            try:
                await ensure_project_initialized(db, project)
            except Exception as exc:
                job.result = {
                    "run_id": run.id,
                    "scope_id": scope.id,
                    "preflight": "initialization_failed",
                }
                raise ValueError(f"项目初始化失败：{exc}") from exc
            if await refresh_stale_implementation_plan(db, project, scope, run):
                job.message = "仓库或项目契约已变化，已基于当前 HEAD 刷新实现计划"
                job.result = {
                    "run_id": run.id,
                    "scope_id": scope.id,
                    "preflight": "stale_plan_refreshed",
                    "planned_commit_sha": run.planned_commit_sha,
                    "contract_fingerprint": run.contract_fingerprint,
                }
                db.commit()
                await publish_job(job)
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
            run.stage = "failed"
            scope.status = DesignStatus.approved
            scope.implementation_status = "changes_pending"
            job.status = JobStatus.cancelled
            job.message = "实现任务已取消"
            db.commit()
            await publish_job(job)
            raise
        except TaskBoundaryViolation as exc:
            await require_boundary_solution(
                db,
                project,
                scope,
                run,
                job,
                exc.failure,
            )
        except Exception as exc:
            if isinstance(exc, (ApprovalRequired, UserSolutionRequired)):
                return
            run.status = JobStatus.failed
            run.stage = "failed"
            scope.status = DesignStatus.approved
            scope.implementation_status = "failed"
            job.status = JobStatus.failed
            job.error = str(exc)
            job.message = "组件实现失败"
            result = job.result if isinstance(job.result, dict) else {}
            job.result = result | {"run_id": run.id, "scope_id": scope.id}
            refresh_batch_status(db, run)
            refresh_dependent_jobs(db, run)
            db.commit()
            await publish_job(job)


def ensure_workspace_ready(
    root: Path,
    run: ImplementationRun,
    scope: DesignScope,
    job: Job,
) -> None:
    remove_transient_system_files(root)
    ensure_default_gitignore(root)
    status = git_status(root)
    if status["is_repository"] and status["dirty"]:
        configure_git_identity(root)
        run_git(root, "add", "--all")
        run_git(root, "commit", "-m", "chore: auto-commit pending changes before implementation")
        status = git_status(root)
        if status["dirty"]:
            changes = str(status.get("changes") or "")
            job.result = {
                "run_id": run.id,
                "scope_id": scope.id,
                "preflight": "dirty_worktree_auto_committed",
                "remaining_changes": changes,
            }


def is_last_batch_run(db: Session, run: ImplementationRun) -> bool:
    if not run.batch_id:
        return True
    remaining = db.scalar(
        select(func.count(ImplementationRun.id)).where(
            ImplementationRun.batch_id == run.batch_id,
            ImplementationRun.id != run.id,
            ImplementationRun.status != JobStatus.completed,
        )
    )
    return not remaining


async def _execute(
    db: Session,
    project: Project,
    scope: DesignScope,
    run: ImplementationRun,
    job: Job,
) -> None:
    root = Path(project.path).resolve()
    plan = ImplementationPlan.model_validate(run.plan)
    validate_plan(plan, project_root=root)
    await prepare_plan_command_approvals(db, project, run)
    db.commit()
    transaction = GitWorktreeTransaction(root, project.slug, f"implement-{run.id}")
    try:
        transaction.provider_config = active_provider(db)
    except Exception:
        pass
    try:
        worktree = transaction.prepare()
        project.git_branch = transaction.branch
        executed_safe_commands: set[str] = set()
        while True:
            plan = ImplementationPlan.model_validate(run.plan)
            validate_plan_contract_boundaries(db, project, scope, plan)
            editor = FileEditor(root, worktree)
            editor.apply(plan.files)
            rebuild_interface_document(
                db,
                project,
                root=worktree,
                pending_scope=scope,
                pending_plan=plan,
                persist_revision=False,
            )
            run.stage = "writing"
            job.progress = 40
            job.message = "文件已写入隔离工作区"
            db.commit()
            await publish_job(job)

            repair_command_failure: dict[str, Any] | None = None
            changed_paths = {str(item["path"]) for item in plan.files}
            contract_problems = [
                *validate_scoped_contract_files(worktree, changed_paths),
                *validate_local_references(worktree, changed_paths),
            ]
            if contract_problems:
                repair_command_failure = {
                    "exit_code": 126,
                    "output": "\n".join(contract_problems),
                    "exception_type": "ContractViolation",
                    "message": (
                        "项目级模块、共享类型、接口或本地引用契约不一致；"
                        "必须先完成契约修复，不能通过新增依赖绕过"
                    ),
                    "contract_problems": contract_problems,
                }
            try:
                if not repair_command_failure:
                    await execute_repair_commands(
                        db,
                        worktree,
                        run,
                        executed_safe_commands,
                    )
            except CommandExecutionError as exc:
                repair_command_failure = exc.failure
            if pending_approvals(db, run.id):
                run.status = JobStatus.interrupted
                run.stage = "waiting_approval"
                scope.status = DesignStatus.approved
                job.status = JobStatus.interrupted
                job.progress = 55
                job.error = None
                job.message = "修复需要用户批准高风险命令"
                job.result = {
                    "run_id": run.id,
                    "scope_id": scope.id,
                    "preflight": "command_approval_required",
                }
                refresh_batch_status(db, run)
                refresh_dependent_jobs(db, run)
                db.commit()
                await publish_job(job)
                raise ApprovalRequired("修复需要用户批准高风险命令")

            failure = repair_command_failure
            if not failure:
                run.stage = "validating"
                job.progress = 60
                job.message = "正在验证当前组件范围"
                db.commit()
                await publish_job(job)
                failure = await execute_validation_commands(db, worktree, run, plan)
            if not failure:
                break
            repeated_failure = bool(
                run.last_failure
                and failure_signature(run.last_failure) == failure_signature(failure)
            )
            run.last_failure = failure

            # ── ContractViolation 自愈 ──
            if (
                failure
                and failure.get("exception_type") == "ContractViolation"
                and run.repair_attempts < run.max_repairs
            ):
                contract_issues = failure.get("contract_problems") or []
                if contract_issues:
                    try:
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
                                "project_maintenance",
                            )
                            if not remaining:
                                failure = {}
                                run.repair_attempts += 1
                                continue
                            failure["output"] = "\n".join(remaining)
                            failure["contract_problems"] = remaining
                    except Exception:
                        pass

            job.result = failure | {"run_id": run.id, "scope_id": scope.id}
            if run.repair_attempts >= run.max_repairs:
                await require_user_solution(
                    db,
                    project,
                    scope,
                    run,
                    job,
                    failure,
                    worktree,
                )

            run.stage = "repairing"
            job.progress = 70
            job.message = f"已完成 {run.repair_attempts} 次有效修复，正在基于源码证据继续诊断"
            db.commit()
            await publish_job(job)
            try:
                history = repair_history(db, run.id)
                evidence = build_repository_diagnostic_bundle(
                    db,
                    project.id,
                    worktree,
                    failure,
                    expansion_level=min(
                        2,
                        sum(
                            1
                            for item in history
                            if failure_signature(item.get("failure")) == failure_signature(failure)
                        ),
                    ),
                )
                # LLM 驱动的循环检测：捕获 fingerprint 无法检测的语义等价循环
                cycle_detection: dict[str, Any] = {
                    "is_futile_cycle": False,
                    "cycle_type": "none",
                    "cycle_description": "",
                    "suggested_exit_action": "continue_repair",
                    "confidence": "low",
                }
                if len(history) >= 2:
                    try:
                        dep_baseline = build_dependency_baseline(worktree)
                        repair_history_for_cycle = []
                        for item in history[-5:]:
                            round_plan = item.get("plan") or {}
                            repair_history_for_cycle.append({
                                "round": item.get("round"),
                                "fingerprint": failure_signature(item.get("failure")),
                                "diagnosis": item.get("diagnosis"),
                                "files": round_plan.get("files", []),
                                "failure": item.get("failure", {}),
                            })
                        provider = active_provider(db)
                        cycle_client = OpenAICompatibleClient(provider)
                        cycle_detection = await detect_repair_cycle(
                            repair_history=repair_history_for_cycle,
                            dependency_baseline=dep_baseline,
                            client=cycle_client,
                        )
                    except Exception:
                        pass
                evidence["cycle_detection"] = cycle_detection
                # 如果检测到无效循环且 failure 重复，停止自动修复
                if cycle_detection["is_futile_cycle"] and repeated_failure:
                    failure = failure | {
                        "cycle_detection": cycle_detection,
                        "message": (
                            f"{failure.get('message') or '实现验证失败'}；"
                            f"检测到修复陷入无效循环：{cycle_detection['cycle_description']}"
                        ),
                    }
                    await require_user_solution(
                        db,
                        project,
                        scope,
                        run,
                        job,
                        failure,
                        worktree,
                    )
                diagnostic_kind = (
                    evidence.get("diagnostics", [{}])[0].get("kind") or "compile_error"
                )
                strategy = {
                    "duplicate_definition": "select_canonical_definition",
                    "missing_symbol": "reuse_compatible_symbol_before_create",
                    "interface_mismatch": ("derive_signature_from_contract_and_consumers"),
                    "module_reference": "repair_from_manifest_and_source_layout",
                    "environment": "separate_environment_failure",
                }.get(diagnostic_kind, "trace_symbol_reference_closure")
                if repeated_failure:
                    strategy += "_expanded"
                forbidden_fingerprints = [
                    evidence_patch_fingerprint(
                        {
                            "files": (item.get("plan") or {}).get("files", []),
                            "capability_changes": [],
                        }
                    )
                    for item in history
                    if isinstance(item.get("plan"), dict)
                ]
                repair, decisions = await generate_valid_repair_plan(
                    db,
                    project,
                    run,
                    failure,
                    worktree,
                    evidence,
                    strategy,
                    forbidden_fingerprints,
                )
            except Exception as exc:
                failure = failure | {
                    "repair_error": str(exc),
                    "message": (
                        f"{failure.get('message') or '实现验证失败'}；"
                        f"模型未能生成可安全执行的修复计划：{exc}"
                    ),
                }
                await require_user_solution(
                    db,
                    project,
                    scope,
                    run,
                    job,
                    failure,
                    worktree,
                )
            _, requires_approval = create_repair_round(
                db,
                run,
                repair,
                failure,
                decisions,
            )
            run.plan_fingerprint = plan_fingerprint(run.plan)
            for approval in pending_approvals(db, run.id):
                approval.source_commit_sha = current_commit(root)
                approval.contract_fingerprint = run.contract_fingerprint
                approval.plan_fingerprint = run.plan_fingerprint
            if failure.get("exception_type") == "ContractViolation":
                run.contract_repair_attempts += 1
            if requires_approval:
                await auto_review_pending_commands(db, project, run)
                requires_approval = bool(pending_approvals(db, run.id))
            db.commit()
            continue
        try:
            run.stage = "integrating"
            job.progress = 90
            job.message = "验证通过，正在集成提交"
            db.commit()
            await publish_job(job)
            synchronize_deferred_interfaces(
                db,
                project,
                scope,
                plan,
                source_run_id=run.id,
            )
            resolve_deferred_interfaces_for_provider(db, scope)
            rebuild_interface_document(
                db,
                project,
                root=worktree,
                pending_scope=scope,
                pending_plan=plan,
                persist_revision=False,
            )
            db.flush()
            sha, branch = await transaction.commit_and_integrate(f"feat: implement {scope.name}")
        except RuntimeError as exc:
            db.rollback()
            if str(exc).startswith("integration_dirty_worktree"):
                job.result = {
                    "run_id": run.id,
                    "scope_id": scope.id,
                    "preflight": "integration_dirty_worktree",
                    "command_output": str(exc).partition("\n")[2],
                }
            raise
    finally:
        transaction.cleanup()
    db.add(GitCheckpoint(implementation_id=run.id, commit_sha=sha, branch=branch))
    updated_contract = ensure_project_contract(db, project)
    run.status = JobStatus.completed
    run.stage = "completed"
    run.last_failure = None
    run.planned_commit_sha = sha
    run.contract_fingerprint = updated_contract.fingerprint
    run.plan_fingerprint = plan_fingerprint(run.plan)
    run.contract_repair_attempts = 0
    reset_repair_cycle(run)
    scope.status = DesignStatus.implemented
    scope.implementation_status = "up_to_date"
    scope.implemented_revision = run.design_revision
    resolve_deferred_interfaces_for_provider(db, scope)
    job.status = JobStatus.completed
    job.progress = 100
    job.message = "组件实现与验证已完成"
    job.result = {"run_id": run.id, "scope_id": scope.id, "commit_sha": sha, "branch": branch}
    implemented_keys: set[str] = set()
    resources = list(
        db.scalars(
            select(SharedCapability).where(
                SharedCapability.project_id == project.id,
            )
        ).all()
    )
    for resource in resources:
        # Prefer explicit bound_scope_id over provider-name matching
        matched = resource.bound_scope_id == scope.id
        if not matched:
            providers = set((resource.instructions or {}).get("extras", {}).get("providers", []))
            if resource.provider != scope.name and scope.name not in providers:
                continue
        resource.implementation_status = "implemented"
        if is_external_category(resource.category):
            resource.availability_status = "unknown"
        else:
            resource.availability_status = "available"
        implemented_keys.add(resource.stable_key)
    reconcile_capabilities_from_repository(
        db,
        project.id,
        Path(project.path),
        implemented_keys,
    )
    # Sync instructions for bound capabilities after reconciliation
    for resource in resources:
        if resource.bound_scope_id == scope.id and resource.stable_key in implemented_keys:
            instructions = dict(resource.instructions or {})
            if not instructions.get("location"):
                instructions["location"] = resource.provider
            resource.instructions = instructions
    consolidate_project_capabilities(db, project.id)
    rebuild_interface_document(db, project)
    refresh_batch_status(db, run)
    refresh_dependent_jobs(db, run)
    db.commit()
    await publish_job(job)


async def execute_repair_commands(
    db: Session,
    worktree: Path,
    run: ImplementationRun,
    executed_safe_commands: set[str],
) -> None:
    safe_commands: list[str] = []
    approval_by_hash = {
        item.command_hash: item
        for item in db.scalars(
            select(ImplementationCommandApproval).where(
                ImplementationCommandApproval.implementation_id == run.id
            )
        ).all()
    }
    for repair_data in list(run.cumulative_repairs or []):
        repair = ImplementationRepairPlan.model_validate(repair_data)
        for item in repair.commands:
            approval = approval_by_hash.get(command_hash(item.command))
            if (
                approval is None
                and item.command not in safe_commands
                and item.command not in executed_safe_commands
            ):
                safe_commands.append(item.command)
    approvals = approved_unexecuted_commands(db, run.id)
    for command in safe_commands:
        try:
            result = await run_command(worktree, command)
        except CommandExecutionError as exc:
            result = exc.failure
        except ValueError as exc:
            result = {
                "exit_code": 126,
                "output": str(exc),
                "exception_type": "CommandValidationError",
                "message": f"修复命令无法安全执行：{command}；{exc}",
            }
        db.add(
            CommandRun(
                implementation_id=run.id,
                command=command,
                exit_code=result["exit_code"],
                output=result["output"],
            )
        )
        if result["exit_code"] != 0:
            raise CommandExecutionError(
                result
                | {
                    "stage": "repair_command",
                    "failed_command": command,
                    "message": f"安全修复命令执行失败：{command}",
                }
            )
        executed_safe_commands.add(command)
    for approval in approvals:
        if command_hash(approval.command) != approval.command_hash:
            approval.status = "expired"
            db.commit()
            raise RuntimeError("已批准命令内容发生变化，需要重新批准")
        approval.status = "executing"
        approval.executed_at = datetime.now(UTC)
        db.commit()
        try:
            result = await run_command(worktree, approval.command, approved=True)
        except CommandExecutionError as exc:
            result = exc.failure
        approval.exit_code = result["exit_code"]
        approval.execution_output = str(result.get("output") or result.get("message") or "")
        approval.status = "executed" if result["exit_code"] == 0 else "failed"
        db.add(
            CommandRun(
                implementation_id=run.id,
                command=approval.command,
                exit_code=result["exit_code"],
                output=approval.execution_output,
            )
        )
        db.commit()
        if result["exit_code"] != 0:
            raise CommandExecutionError(
                result
                | {
                    "stage": "approved_command",
                    "failed_command": approval.command,
                    "message": f"已批准命令执行失败：{approval.command}",
                }
            )


async def execute_validation_commands(
    db: Session,
    worktree: Path,
    run: ImplementationRun,
    plan: ImplementationPlan,
) -> dict[str, Any] | None:
    previous_failed_command = (
        str(run.last_failure.get("failed_command"))
        if isinstance(run.last_failure, dict) and run.last_failure.get("failed_command")
        else None
    )
    for index, validation_command in enumerate(plan.validation.commands):
        command = validation_command.command
        try:
            result = await run_command(worktree, command)
        except CommandExecutionError as exc:
            result = exc.failure
        except ValueError as exc:
            result = {
                "exit_code": 126,
                "output": str(exc),
                "exception_type": "CommandValidationError",
                "message": f"验证命令无法安全执行：{command}；{exc}",
            }
        db.add(
            CommandRun(
                implementation_id=run.id,
                command=command,
                exit_code=result.get("exit_code"),
                output=str(result.get("output") or result.get("message") or ""),
            )
        )
        if result.get("exit_code") != 0:
            return result | {
                "stage": "validation",
                "failed_command": command,
                "failed_command_index": index,
                "command_output": str(result.get("output") or ""),
            }
        if previous_failed_command == command:
            reset_repair_cycle(run)
            run.last_failure = None
            previous_failed_command = None
            db.commit()
    return None


async def run_command(
    root: Path,
    command: str,
    *,
    approved: bool = False,
) -> dict[str, Any]:
    settings = get_settings()
    del approved
    steps = parse_command(command)
    credential_sandbox = settings.data_dir / "credential-sandbox"
    docker_config = credential_sandbox / "docker"
    github_config = credential_sandbox / "github-cli"
    docker_config.mkdir(parents=True, exist_ok=True)
    github_config.mkdir(parents=True, exist_ok=True)
    safe_env = {
        key: value
        for key, value in os.environ.items()
        if key in {"PATH", "HOME", "USER", "LANG", "LC_ALL", "TMPDIR"}
    }
    node24_bin = Path("/opt/homebrew/opt/node@24/bin")
    if node24_bin.is_dir():
        safe_env["PATH"] = f"{node24_bin}{os.pathsep}{safe_env.get('PATH', '')}"
    safe_env.update(
        {
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_ASKPASS": "/usr/bin/false",
            "GCM_INTERACTIVE": "Never",
            "SSH_ASKPASS": "/usr/bin/false",
            "SSH_ASKPASS_REQUIRE": "never",
            "GIT_SSH_COMMAND": "ssh -o BatchMode=yes -o PasswordAuthentication=no",
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "credential.helper",
            "GIT_CONFIG_VALUE_0": "",
            "CI": "true",
            "NONINTERACTIVE": "1",
            "PIP_NO_INPUT": "1",
            "PIP_CONFIG_FILE": os.devnull,
            "COMPOSER_NO_INTERACTION": "1",
            "COMPOSER_AUTH": "{}",
            "NETRC": os.devnull,
            "NPM_CONFIG_USERCONFIG": os.devnull,
            "DOTNET_CLI_TELEMETRY_OPTOUT": "1",
            "DOTNET_NOLOGO": "1",
            "NUGET_CREDENTIALPROVIDER_SESSIONTOKENCACHE_ENABLED": "false",
            "DOCKER_CONFIG": str(docker_config),
            "GH_CONFIG_DIR": str(github_config),
        }
    )
    cwd = root
    output_parts: list[str] = []
    last_exit_code = 0
    for step in steps:
        argv = step.argv
        if argv[0] == "cd":
            cwd = ensure_within(root, cwd / argv[1])
            if not cwd.is_dir():
                raise CommandExecutionError(
                    {
                        "exit_code": 127,
                        "output": "",
                        "exception_type": "WorkingDirectoryNotFound",
                        "argv": argv,
                        "missing_path": argv[1],
                        "message": f"验证命令目录不存在：{argv[1]}",
                    }
                )
            continue
        if Path(argv[0]).name == "go":
            validate_go_module_imports(cwd)
        if command_may_resolve_dependencies(argv):
            validate_dependency_references(cwd)
        try:
            process = await asyncio.create_subprocess_exec(
                *argv,
                cwd=cwd,
                env=safe_env,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
            )
        except FileNotFoundError as exc:
            raise CommandExecutionError(
                {
                    "exit_code": 127,
                    "output": str(exc),
                    "exception_type": "FileNotFoundError",
                    "argv": argv,
                    "missing_executable": argv[0],
                    "message": f"找不到命令所需的可执行程序：{argv[0]}",
                }
            ) from exc
        except OSError as exc:
            raise CommandExecutionError(
                {
                    "exit_code": 126,
                    "output": str(exc),
                    "exception_type": type(exc).__name__,
                    "argv": argv,
                    "message": f"无法启动命令：{command}",
                }
            ) from exc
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
            raise CommandExecutionError(
                {
                    "exit_code": 124,
                    "output": "".join(output_parts),
                    "exception_type": "TimeoutError",
                    "argv": argv,
                    "message": f"命令执行超时：{command}",
                }
            ) from None
        text = output.decode(errors="replace")
        if text:
            output_parts.append(text)
        last_exit_code = int(process.returncode or 0)
        if last_exit_code != 0:
            break
    combined_output = "".join(output_parts)[-settings.max_command_output :]
    result: dict[str, Any] = {
        "exit_code": last_exit_code,
        "output": combined_output,
    }
    if last_exit_code != 0 and remote_auth_failure(combined_output):
        result.update(
            {
                "exception_type": "RemoteCredentialRequired",
                "message": (
                    "命令尝试访问需要认证的远程资源，已阻止系统凭据交互；"
                    "请修复错误的内部依赖/仓库地址，或通过命令审批明确处理远程依赖"
                ),
            }
        )
    return result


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
    if job.project_id:
        await event_bus.publish(
            {
                "type": "implementation.workbench.updated",
                "project_id": job.project_id,
            }
        )
