from pathlib import Path

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import (
    CapabilityCandidate,
    DesignExpansionRun,
    DesignScope,
    DesignStatus,
    Job,
    JobStatus,
    Project,
    SharedCapability,
    TechnologyRoute,
)
from app.schemas import (
    CapabilityCandidateRead,
    DesignExpansionRead,
    DesignExpansionRetryRequest,
    SharedCapabilityDetail,
    SharedCapabilityRead,
    SharedCapabilityWrite,
    TechnologyRouteRead,
    TechnologyRouteUpdate,
)
from app.services.capabilities import (
    capability_stable_key,
    consolidate_project_capabilities,
    find_capability,
    prune_non_shareable_capabilities,
)
from app.services.design import mark_descendants_stale, next_technology_revision
from app.services.expansion import launch_expansion

router = APIRouter(tags=["workspace"])


def project_or_404(db: Session, project_id: str) -> Project:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "未找到项目")
    return project


@router.get("/projects/{project_id}/technology", response_model=TechnologyRouteRead)
def read_technology(project_id: str, db: Session = Depends(get_db)) -> TechnologyRoute:
    project = project_or_404(db, project_id)
    route = db.scalar(
        select(TechnologyRoute)
        .where(TechnologyRoute.project_id == project_id)
        .order_by(TechnologyRoute.revision.desc())
    )
    if not route:
        languages = list((project.scan_summary or {}).get("languages", {}).keys())
        items = (
            [
                {
                    "category": "language",
                    "name": "现有编程语言",
                    "choice": "、".join(languages),
                    "purpose": "根据已导入仓库识别，可继续修改",
                }
            ]
            if languages
            else []
        )
        route = TechnologyRoute(
            project_id=project.id,
            revision=1,
            status="draft",
            content={
                "summary": "请补充并确认项目的具体技术路线。",
                "items": items,
            },
        )
        db.add(route)
        db.commit()
        db.refresh(route)
    return route


@router.put("/projects/{project_id}/technology", response_model=TechnologyRouteRead)
def update_technology(
    project_id: str,
    payload: TechnologyRouteUpdate,
    db: Session = Depends(get_db),
) -> TechnologyRoute:
    project_or_404(db, project_id)
    previous = db.scalar(
        select(TechnologyRoute)
        .where(TechnologyRoute.project_id == project_id)
        .order_by(TechnologyRoute.revision.desc())
    )
    route = TechnologyRoute(
        project_id=project_id,
        revision=next_technology_revision(db, project_id),
        status="draft",
        content=payload.content.model_dump(),
    )
    db.add(route)
    if previous and previous.status == "approved":
        roots = db.scalars(
            select(DesignScope).where(
                DesignScope.project_id == project_id,
                DesignScope.parent_scope_id.is_(None),
            )
        ).all()
        for root in roots:
            root.status = DesignStatus.stale
            mark_descendants_stale(db, root.id)
    db.commit()
    db.refresh(route)
    return route


@router.post("/projects/{project_id}/technology/approve", response_model=TechnologyRouteRead)
def approve_technology(project_id: str, db: Session = Depends(get_db)) -> TechnologyRoute:
    project_or_404(db, project_id)
    route = db.scalar(
        select(TechnologyRoute)
        .where(TechnologyRoute.project_id == project_id)
        .order_by(TechnologyRoute.revision.desc())
    )
    if not route:
        raise HTTPException(404, "尚未生成技术路线")
    route.status = "approved"
    db.commit()
    db.refresh(route)
    return route


def stable_key(payload: SharedCapabilityWrite) -> str:
    return capability_stable_key(
        payload.category,
        payload.name,
        payload.instructions.model_dump(),
    )


@router.get(
    "/projects/{project_id}/capabilities",
    response_model=list[SharedCapabilityRead],
)
def list_capabilities(
    project_id: str,
    db: Session = Depends(get_db),
) -> list[SharedCapability]:
    project = project_or_404(db, project_id)
    sync_capabilities_from_repository(db, project)
    return list(
        db.scalars(
            select(SharedCapability)
            .where(SharedCapability.project_id == project_id)
            .order_by(SharedCapability.category, SharedCapability.name)
        ).all()
    )


def sync_capabilities_from_repository(db: Session, project: Project) -> None:
    from app.services.repository_analysis import (
        ANALYZABLE_SUFFIXES,
        parse_file,
    )

    root = Path(project.path)
    files = list((project.scan_summary or {}).get("files", []))
    current_files = [
        path.relative_to(root).as_posix()
        for path in root.rglob("*")
        if path.is_file()
        and ".git" not in path.parts
        and path.suffix.lower() in ANALYZABLE_SUFFIXES
    ]
    files = list(dict.fromkeys([*files, *current_files]))
    capabilities = list(
        db.scalars(select(SharedCapability).where(SharedCapability.project_id == project.id)).all()
    )
    allow_discovery = not capabilities
    changed = False
    for relative in files[:500]:
        path = root / relative
        if (
            path.suffix.lower() not in ANALYZABLE_SUFFIXES
            or not path.is_file()
            or path.stat().st_size > 200_000
        ):
            continue
        fact = parse_file(root, relative)
        if not fact:
            continue
        lines = path.read_text(errors="replace").splitlines()
        for symbol in fact.symbols[:60]:
            category = (
                symbol.kind if symbol.kind in {"function", "interface", "type"} else "function"
            )
            name = symbol.name
            signature = "\n".join(lines[symbol.line_start - 1 : symbol.line_end]).strip()
            instructions = {"signature": signature}
            existing = find_capability(
                capabilities,
                category,
                name,
                instructions,
                provider=relative,
                summary=f"从 {relative} 自动识别",
            )
            if existing:
                if existing.implementation_status != "implemented":
                    existing.implementation_status = "implemented"
                    changed = True
                if existing.source != "repository":
                    existing.source = "repository"
                    changed = True
                if not existing.provider or existing.provider != relative:
                    existing.provider = relative
                    changed = True
                if signature and (existing.instructions or {}).get("signature") != signature:
                    existing.instructions = dict(existing.instructions or {}) | {
                        "signature": signature
                    }
                    changed = True
                continue
            if not allow_discovery:
                continue
            resource = SharedCapability(
                project_id=project.id,
                stable_key=capability_stable_key(
                    category,
                    name,
                    instructions,
                ),
                category=category,
                name=name,
                summary=f"从 {relative} 自动识别",
                provider=relative,
                source="repository",
                status="ready",
                implementation_status="implemented",
                instructions=instructions,
            )
            db.add(resource)
            capabilities.append(resource)
            changed = True
    if consolidate_project_capabilities(db, project.id):
        changed = True
    if changed:
        db.commit()


@router.post(
    "/projects/{project_id}/capabilities",
    response_model=SharedCapabilityDetail,
)
def create_capability(
    project_id: str,
    payload: SharedCapabilityWrite,
    db: Session = Depends(get_db),
) -> SharedCapability:
    project_or_404(db, project_id)
    key = stable_key(payload)
    capabilities = list(
        db.scalars(select(SharedCapability).where(SharedCapability.project_id == project_id)).all()
    )
    existing = find_capability(
        capabilities,
        payload.category,
        payload.name,
        payload.instructions.model_dump(),
        provider=payload.provider,
        summary=payload.summary,
    )
    if existing:
        raise HTTPException(409, "能力目录中已存在相同条目")
    values = payload.model_dump(exclude={"stable_key"})
    values["instructions"] = payload.instructions.model_dump()
    item = SharedCapability(
        project_id=project_id,
        stable_key=key,
        **values,
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


@router.get(
    "/capabilities/{capability_id}/instructions",
    response_model=SharedCapabilityDetail,
)
def read_capability_instructions(
    capability_id: str,
    db: Session = Depends(get_db),
) -> SharedCapability:
    item = db.get(SharedCapability, capability_id)
    if not item:
        raise HTTPException(404, "未找到共享能力")
    return item


@router.put("/capabilities/{capability_id}", response_model=SharedCapabilityDetail)
def update_capability(
    capability_id: str,
    payload: SharedCapabilityWrite,
    db: Session = Depends(get_db),
) -> SharedCapability:
    item = db.get(SharedCapability, capability_id)
    if not item:
        raise HTTPException(404, "未找到共享能力")
    capabilities = list(
        db.scalars(
            select(SharedCapability).where(
                SharedCapability.project_id == item.project_id,
                SharedCapability.id != item.id,
            )
        ).all()
    )
    duplicate = find_capability(
        capabilities,
        payload.category,
        payload.name,
        payload.instructions.model_dump(),
        provider=payload.provider,
        summary=payload.summary,
    )
    if duplicate:
        raise HTTPException(409, "能力目录中已存在相同条目")
    values = payload.model_dump(exclude={"stable_key"})
    values["instructions"] = payload.instructions.model_dump()
    for key, value in values.items():
        setattr(item, key, value)
    item.stable_key = stable_key(payload)
    db.commit()
    db.refresh(item)
    return item


@router.delete("/capabilities/{capability_id}", status_code=204)
def delete_capability(capability_id: str, db: Session = Depends(get_db)) -> None:
    item = db.get(SharedCapability, capability_id)
    if not item:
        raise HTTPException(404, "未找到共享能力")
    db.delete(item)
    db.commit()


@router.post(
    "/projects/{project_id}/capabilities/prune",
    response_model=list[SharedCapabilityRead],
)
def prune_capabilities(
    project_id: str,
    db: Session = Depends(get_db),
) -> list[SharedCapability]:
    project_or_404(db, project_id)
    prune_non_shareable_capabilities(db, project_id)
    consolidate_project_capabilities(db, project_id)
    db.commit()
    return list(
        db.scalars(
            select(SharedCapability)
            .where(SharedCapability.project_id == project_id)
            .order_by(SharedCapability.category, SharedCapability.name)
        ).all()
    )


@router.get(
    "/projects/{project_id}/capability-candidates",
    response_model=list[CapabilityCandidateRead],
)
def list_capability_candidates(
    project_id: str,
    db: Session = Depends(get_db),
) -> list[CapabilityCandidate]:
    project_or_404(db, project_id)
    return list(
        db.scalars(
            select(CapabilityCandidate)
            .where(CapabilityCandidate.project_id == project_id)
            .order_by(CapabilityCandidate.created_at.desc())
        ).all()
    )


@router.post(
    "/capability-candidates/{candidate_id}/accept",
    response_model=SharedCapabilityDetail,
)
def accept_capability_candidate(
    candidate_id: str,
    payload: SharedCapabilityWrite | None = Body(default=None),
    db: Session = Depends(get_db),
) -> SharedCapability:
    candidate = db.get(CapabilityCandidate, candidate_id)
    if not candidate:
        raise HTTPException(404, "未找到能力候选")
    if candidate.status != "pending":
        raise HTTPException(409, "该候选已经处理")
    candidate_payload = payload or SharedCapabilityWrite(
        category=candidate.category,
        name=candidate.name,
        summary=candidate.summary,
        provider=candidate.provider,
        source="extracted",
        instructions=candidate.instructions,
    )
    capabilities = list(
        db.scalars(
            select(SharedCapability).where(SharedCapability.project_id == candidate.project_id)
        ).all()
    )
    instructions = candidate_payload.instructions.model_dump()
    duplicate = find_capability(
        capabilities,
        candidate_payload.category,
        candidate_payload.name,
        instructions,
        provider=candidate_payload.provider,
        summary=candidate_payload.summary,
    )
    if duplicate:
        candidate.status = "accepted"
        db.commit()
        db.refresh(duplicate)
        return duplicate
    values = candidate_payload.model_dump(exclude={"stable_key"})
    values["instructions"] = instructions
    item = SharedCapability(
        project_id=candidate.project_id,
        stable_key=capability_stable_key(
            candidate_payload.category,
            candidate_payload.name,
            instructions,
        ),
        **values,
    )
    db.add(item)
    candidate.status = "accepted"
    db.commit()
    db.refresh(item)
    return item


@router.post(
    "/capability-candidates/{candidate_id}/reject",
    response_model=CapabilityCandidateRead,
)
def reject_capability_candidate(
    candidate_id: str,
    db: Session = Depends(get_db),
) -> CapabilityCandidate:
    candidate = db.get(CapabilityCandidate, candidate_id)
    if not candidate:
        raise HTTPException(404, "未找到能力候选")
    candidate.status = "rejected"
    db.commit()
    db.refresh(candidate)
    return candidate


def create_expansion(
    db: Session,
    scope: DesignScope,
    *,
    auto_approve_descendants: bool = False,
) -> DesignExpansionRun:
    existing = db.scalar(
        select(DesignExpansionRun).where(
            DesignExpansionRun.root_scope_id == scope.id,
            DesignExpansionRun.status.in_([JobStatus.queued, JobStatus.running]),
        )
    )
    if existing:
        if auto_approve_descendants and not existing.auto_approve_descendants:
            existing.auto_approve_descendants = True
            db.commit()
            db.refresh(existing)
        return existing
    job = Job(
        project_id=scope.project_id,
        kind="design_expansion",
        status=JobStatus.queued,
        progress=0,
        message="递归设计已排队",
    )
    db.add(job)
    db.flush()
    run = DesignExpansionRun(
        project_id=scope.project_id,
        root_scope_id=scope.id,
        job_id=job.id,
        status=JobStatus.queued,
        max_depth=32,
        node_limit=1000,
        auto_approve_descendants=auto_approve_descendants,
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    launch_expansion(run.id)
    return run


@router.get("/projects/{project_id}/expansions", response_model=list[DesignExpansionRead])
def list_expansions(project_id: str, db: Session = Depends(get_db)) -> list[DesignExpansionRun]:
    project_or_404(db, project_id)
    return list(
        db.scalars(
            select(DesignExpansionRun)
            .where(DesignExpansionRun.project_id == project_id)
            .order_by(DesignExpansionRun.created_at.desc())
        ).all()
    )


@router.post("/expansions/{run_id}/dismiss", response_model=DesignExpansionRead)
def dismiss_expansion(run_id: str, db: Session = Depends(get_db)) -> DesignExpansionRun:
    """将递归设计任务从队列中移除。"""
    run = db.get(DesignExpansionRun, run_id)
    if not run:
        raise HTTPException(404, "未找到递归设计任务")
    if run.status not in {
        JobStatus.queued,
        JobStatus.running,
        JobStatus.failed,
        JobStatus.interrupted,
        JobStatus.cancelled,
    }:
        raise HTTPException(409, "只有未完成的任务可以移除")
    run.status = JobStatus.completed
    job = db.get(Job, run.job_id) if run.job_id else None
    if job:
        job.status = JobStatus.cancelled
        job.message = "递归设计任务已从队列移除"
    db.commit()
    return run


@router.post("/expansions/{run_id}/retry", response_model=DesignExpansionRead)
async def retry_expansion(
    run_id: str,
    payload: DesignExpansionRetryRequest = Body(default_factory=DesignExpansionRetryRequest),
    db: Session = Depends(get_db),
) -> DesignExpansionRun:
    run = db.get(DesignExpansionRun, run_id)
    if not run:
        raise HTTPException(404, "未找到递归设计任务")
    if run.status != JobStatus.failed:
        raise HTTPException(409, "只有失败的递归任务可以重试")
    if payload.max_depth is not None:
        run.max_depth = payload.max_depth
    if payload.node_limit is not None:
        run.node_limit = payload.node_limit
    run.status = JobStatus.queued
    run.failed_branches = []
    job = db.get(Job, run.job_id) if run.job_id else None
    if job:
        job.status = JobStatus.queued
        job.progress = 0
        job.error = None
        job.message = f"递归设计重试已排队（最大深度 {run.max_depth}，节点上限 {run.node_limit}）"
    db.commit()
    launch_expansion(run.id)
    return run
