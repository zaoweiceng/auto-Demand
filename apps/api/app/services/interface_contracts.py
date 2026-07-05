import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    DeferredInterface,
    DesignScope,
    ImplementationRun,
    InterfaceContractRevision,
    JobStatus,
    Project,
    ProjectActionRun,
    SharedCapability,
)
from app.schemas import ImplementationPlan, InterfaceContractRef
from app.services.capabilities import is_external_category
from app.services.project_contracts import current_commit

INTERFACE_DOCUMENT_PATH = Path("doc/ai-interface-contracts.json")
INTERFACE_SCHEMA_VERSION = 1


def _fingerprint(payload: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


def _ref_payload(
    ref: InterfaceContractRef,
    *,
    direction: str,
    scope_id: str,
) -> dict[str, Any]:
    payload = ref.model_dump()
    payload["direction"] = direction
    payload["declared_by_scope_id"] = scope_id
    payload["fingerprint"] = _fingerprint(payload)
    return payload


def build_interface_document(
    db: Session,
    project: Project,
    *,
    pending_scope: DesignScope | None = None,
    pending_plan: ImplementationPlan | None = None,
) -> dict[str, Any]:
    scopes = list(
        db.scalars(
            select(DesignScope)
            .where(DesignScope.project_id == project.id)
            .order_by(DesignScope.depth, DesignScope.created_at)
        ).all()
    )
    latest_plans: dict[str, ImplementationPlan] = {}
    for scope in scopes:
        run = db.scalar(
            select(ImplementationRun)
            .where(
                ImplementationRun.scope_id == scope.id,
                ImplementationRun.status == JobStatus.completed,
            )
            .order_by(ImplementationRun.created_at.desc())
        )
        if run:
            try:
                latest_plans[scope.id] = ImplementationPlan.model_validate(run.plan)
            except Exception:
                pass
    if pending_scope and pending_plan:
        latest_plans[pending_scope.id] = pending_plan

    modules: list[dict[str, Any]] = []
    interfaces: dict[str, dict[str, Any]] = {}
    for scope in scopes:
        plan = latest_plans.get(scope.id)
        modules.append(
            {
                "scope_id": scope.id,
                "parent_scope_id": scope.parent_scope_id,
                "name": scope.name,
                "depth": scope.depth,
                "revision": scope.revision,
                "implemented_revision": (
                    scope.revision
                    if pending_scope and scope.id == pending_scope.id
                    else scope.implemented_revision
                ),
                "implementation_status": (
                    "up_to_date"
                    if pending_scope and scope.id == pending_scope.id
                    else scope.implementation_status
                ),
                "owned_paths": list(plan.owned_paths) if plan else [],
                "provides": [item.interface_id for item in plan.provides] if plan else [],
                "requires": [item.interface_id for item in plan.requires] if plan else [],
            }
        )
        if not plan:
            continue
        for ref in plan.provides:
            payload = _ref_payload(ref, direction="provides", scope_id=scope.id)
            payload["owner_scope_id"] = ref.owner_scope_id or scope.id
            payload["status"] = (
                "implemented"
                if pending_scope and scope.id == pending_scope.id
                else ref.status
            )
            interfaces[ref.interface_id] = payload
        for ref in plan.requires:
            existing = interfaces.get(ref.interface_id)
            if existing:
                consumers = set(existing.get("consumers", []))
                consumers.add(scope.id)
                existing["consumers"] = sorted(consumers)
            else:
                payload = _ref_payload(ref, direction="requires", scope_id=scope.id)
                payload["consumers"] = sorted(set([*ref.consumers, scope.id]))
                interfaces[ref.interface_id] = payload

    deferred = list(
        db.scalars(
            select(DeferredInterface).where(
                DeferredInterface.project_id == project.id,
                DeferredInterface.status != "resolved",
            )
        ).all()
    )
    deferred_payloads = [
        {
            "interface_id": item.interface_id,
            "provider_scope_id": item.provider_scope_id,
            "consumer_scope_id": item.consumer_scope_id,
            "signature": item.signature,
            "status": (
                "implementation_available"
                if pending_scope and item.provider_scope_id == pending_scope.id
                else item.status
            ),
            "stub_paths": list(item.stub_paths or []),
            "evidence_paths": list(item.evidence_paths or []),
        }
        for item in deferred
    ]
    if pending_scope and pending_plan:
        existing_keys = {
            (item["interface_id"], item["consumer_scope_id"])
            for item in deferred_payloads
        }
        for ref in pending_plan.requires:
            provider = (
                db.get(DesignScope, ref.owner_scope_id)
                if ref.owner_scope_id
                else None
            )
            provider_ready = bool(
                provider
                and (
                    provider.id == pending_scope.id
                    or (
                        provider.implemented_revision == provider.revision
                        and provider.implementation_status == "up_to_date"
                    )
                )
            )
            key = (ref.interface_id, pending_scope.id)
            if provider_ready or key in existing_keys:
                continue
            deferred_payloads.append(
                {
                    "interface_id": ref.interface_id,
                    "provider_scope_id": ref.owner_scope_id,
                    "consumer_scope_id": pending_scope.id,
                    "signature": ref.signature,
                    "status": "stubbed",
                    "stub_paths": sorted(
                        set([*ref.evidence_paths, *pending_plan.contract_changes])
                    ),
                    "evidence_paths": list(ref.evidence_paths),
                }
            )
    document = {
        "schema_version": INTERFACE_SCHEMA_VERSION,
        "project_id": project.id,
        "project_name": project.name,
        "modules": modules,
        "interfaces": sorted(interfaces.values(), key=lambda item: item["interface_id"]),
        "deferred_interfaces": deferred_payloads,
    }
    document["fingerprint"] = _fingerprint(document)
    return document


def write_interface_document(root: Path, document: dict[str, Any]) -> Path:
    target = root / INTERFACE_DOCUMENT_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n")
    return target


def rebuild_interface_document(
    db: Session,
    project: Project,
    *,
    root: Path | None = None,
    pending_scope: DesignScope | None = None,
    pending_plan: ImplementationPlan | None = None,
    persist_revision: bool = True,
) -> dict[str, Any]:
    repository = (root or Path(project.path)).resolve()
    document = build_interface_document(
        db,
        project,
        pending_scope=pending_scope,
        pending_plan=pending_plan,
    )
    write_interface_document(repository, document)
    if persist_revision:
        latest = db.scalar(
            select(InterfaceContractRevision)
            .where(InterfaceContractRevision.project_id == project.id)
            .order_by(InterfaceContractRevision.revision.desc())
        )
        if not latest or latest.fingerprint != document["fingerprint"]:
            revision = int(
                db.scalar(
                    select(func.max(InterfaceContractRevision.revision)).where(
                        InterfaceContractRevision.project_id == project.id
                    )
                )
                or 0
            ) + 1
            db.add(
                InterfaceContractRevision(
                    project_id=project.id,
                    revision=revision,
                    source_commit_sha=current_commit(repository),
                    fingerprint=document["fingerprint"],
                    document=document,
                )
            )
    return document


def latest_interface_document(db: Session, project: Project) -> dict[str, Any]:
    latest = db.scalar(
        select(InterfaceContractRevision)
        .where(InterfaceContractRevision.project_id == project.id)
        .order_by(InterfaceContractRevision.revision.desc())
    )
    if latest:
        return dict(latest.document or {})
    return build_interface_document(db, project)


def synchronize_deferred_interfaces(
    db: Session,
    project: Project,
    scope: DesignScope,
    plan: ImplementationPlan,
    *,
    source_run_id: str,
) -> list[DeferredInterface]:
    result: list[DeferredInterface] = []
    for ref in plan.requires:
        provider = db.get(DesignScope, ref.owner_scope_id) if ref.owner_scope_id else None
        provider_ready = bool(
            provider
            and provider.implemented_revision is not None
            and provider.implemented_revision == provider.revision
            and provider.implementation_status == "up_to_date"
        )
        existing = db.scalar(
            select(DeferredInterface).where(
                DeferredInterface.project_id == project.id,
                DeferredInterface.interface_id == ref.interface_id,
                DeferredInterface.consumer_scope_id == scope.id,
            )
        )
        if provider_ready:
            if existing and existing.status != "resolved":
                existing.status = "resolved"
                existing.resolved_at = datetime.now(UTC)
            continue
        stub_paths = sorted(
            set(
                [
                    *ref.evidence_paths,
                    *plan.contract_changes,
                ]
            )
        )
        if not ref.signature:
            raise ValueError(
                f"未实现依赖 {ref.interface_id} 缺少真实接口签名，禁止猜测或生成空接口"
            )
        if not stub_paths:
            raise ValueError(
                f"未实现依赖 {ref.interface_id} 必须声明可编译契约桩的证据路径"
            )
        if not existing:
            existing = DeferredInterface(
                project_id=project.id,
                interface_id=ref.interface_id,
                consumer_scope_id=scope.id,
            )
            db.add(existing)
        existing.provider_scope_id = ref.owner_scope_id
        existing.signature = ref.signature
        existing.status = "stubbed"
        existing.stub_paths = stub_paths
        existing.evidence_paths = list(ref.evidence_paths)
        existing.source_run_id = source_run_id
        existing.resolved_at = None
        result.append(existing)
    return result


def resolve_deferred_interfaces_for_provider(
    db: Session,
    scope: DesignScope,
) -> None:
    rows = list(
        db.scalars(
            select(DeferredInterface).where(
                DeferredInterface.project_id == scope.project_id,
                DeferredInterface.provider_scope_id == scope.id,
                DeferredInterface.status != "resolved",
            )
        ).all()
    )
    for item in rows:
        item.status = "implementation_available"


def record_project_action_deferred_interface(
    db: Session,
    project: Project,
    run: ProjectActionRun,
    diagnosis: dict[str, Any],
) -> DeferredInterface | None:
    if diagnosis.get("kind") != "unimplemented_dependency":
        return None
    interface_id = str(diagnosis.get("interface_id") or "").strip()
    signature = str(diagnosis.get("signature") or "").strip()
    consumer_scope_id = str(diagnosis.get("consumer_scope_id") or "").strip() or None
    if not interface_id or not signature:
        raise ValueError("unimplemented_dependency 必须包含 interface_id 和真实 signature")
    existing = db.scalar(
        select(DeferredInterface).where(
            DeferredInterface.project_id == project.id,
            DeferredInterface.interface_id == interface_id,
            DeferredInterface.consumer_scope_id == consumer_scope_id,
        )
    )
    if not existing:
        existing = DeferredInterface(
            project_id=project.id,
            interface_id=interface_id,
            consumer_scope_id=consumer_scope_id,
        )
        db.add(existing)
    existing.provider_scope_id = (
        str(diagnosis.get("provider_scope_id") or "").strip() or None
    )
    existing.signature = signature
    existing.status = "stubbed"
    existing.stub_paths = list(diagnosis.get("stub_paths") or [])
    existing.evidence_paths = list(diagnosis.get("evidence_paths") or [])
    existing.source_run_id = run.id
    existing.resolved_at = None
    return existing


def resolve_interfaces_after_integration(
    db: Session,
    project: Project,
    interface_ids: list[str],
) -> None:
    if not interface_ids:
        return
    rows = list(
        db.scalars(
            select(DeferredInterface).where(
                DeferredInterface.project_id == project.id,
                DeferredInterface.interface_id.in_(interface_ids),
                DeferredInterface.status != "resolved",
            )
        ).all()
    )
    now = datetime.now(UTC)
    for item in rows:
        item.status = "resolved"
        item.resolved_at = now


def integration_readiness(db: Session, project: Project) -> dict[str, Any]:
    scopes = list(
        db.scalars(
            select(DesignScope)
            .where(DesignScope.project_id == project.id)
            .order_by(DesignScope.depth, DesignScope.created_at)
        ).all()
    )
    blockers = [
        f"{scope.name}：尚未完成当前 revision"
        for scope in scopes
        if scope.implemented_revision != scope.revision
        or scope.implementation_status != "up_to_date"
    ]
    deferred = list(
        db.scalars(
            select(DeferredInterface).where(
                DeferredInterface.project_id == project.id,
                DeferredInterface.status != "resolved",
            )
        ).all()
    )
    warnings = [
        f"接口 {item.interface_id}：联调时需核对 {item.status}" for item in deferred
    ]
    external_capabilities = list(
        db.scalars(
            select(SharedCapability).where(
                SharedCapability.project_id == project.id,
            )
        ).all()
    )
    unavailable = [
        item
        for item in external_capabilities
        if is_external_category(item.category) and item.availability_status == "unavailable"
    ]
    warnings.extend([
        f"外部能力 {item.name}：不可用（最近一次测试失败）" for item in unavailable
    ])
    return {
        "ready": not blockers,
        "blockers": blockers,
        "warnings": warnings,
        "scope_count": len(scopes),
        "unresolved_interface_count": len(deferred),
    }
