import re
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import (
    DesignExpansionRun,
    DesignScope,
    DesignStatus,
    Job,
    JobStatus,
    Project,
    SharedResource,
    TechnologyRoute,
)
from app.schemas import (
    DesignExpansionRead,
    SharedResourceRead,
    SharedResourceWrite,
    TechnologyRouteRead,
    TechnologyRouteUpdate,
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
        items = [
            {
                "category": "language",
                "name": "现有编程语言",
                "choice": "、".join(languages),
                "purpose": "根据已导入仓库识别，可继续修改",
            }
        ] if languages else []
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


def stable_key(payload: SharedResourceWrite) -> str:
    if payload.stable_key:
        return payload.stable_key
    normalized = re.sub(r"[^a-z0-9]+", "-", payload.name.lower()).strip("-")
    return f"{payload.category}:{normalized or 'resource'}"


@router.get("/projects/{project_id}/shared", response_model=list[SharedResourceRead])
def list_shared(project_id: str, db: Session = Depends(get_db)) -> list[SharedResource]:
    project = project_or_404(db, project_id)
    sync_shared_from_repository(db, project)
    return list(
        db.scalars(
            select(SharedResource)
            .where(SharedResource.project_id == project_id)
            .order_by(SharedResource.category, SharedResource.name)
        ).all()
    )


def sync_shared_from_repository(db: Session, project: Project) -> None:
    root = Path(project.path)
    files = (project.scan_summary or {}).get("files", [])
    patterns = {
        ".py": [
            ("function", re.compile(r"^def\s+([A-Za-z_]\w*)\s*(\([^\n]*\))", re.MULTILINE)),
            (
                "api",
                re.compile(
                    r"^@\w+\.(?:get|post|put|patch|delete)\([\"']([^\"']+)",
                    re.MULTILINE,
                ),
            ),
        ],
        ".ts": [
            (
                "function",
                re.compile(
                    r"export\s+(?:async\s+)?function\s+([A-Za-z_]\w*)\s*(\([^\n]*\))"
                ),
            ),
            ("interface", re.compile(r"export\s+interface\s+([A-Za-z_]\w*)")),
            ("type", re.compile(r"export\s+type\s+([A-Za-z_]\w*)")),
        ],
        ".tsx": [
            (
                "function",
                re.compile(
                    r"export\s+(?:async\s+)?function\s+([A-Za-z_]\w*)\s*(\([^\n]*\))"
                ),
            ),
            ("interface", re.compile(r"export\s+interface\s+([A-Za-z_]\w*)")),
        ],
    }
    changed = False
    for relative in files[:200]:
        path = root / relative
        candidates = patterns.get(path.suffix.lower())
        if not candidates or not path.is_file() or path.stat().st_size > 200_000:
            continue
        try:
            text = path.read_text(errors="replace")
        except OSError:
            continue
        for category, pattern in candidates:
            for match in list(pattern.finditer(text))[:30]:
                name = match.group(1)
                signature = "".join(match.groups()[1:]) if len(match.groups()) > 1 else ""
                key = f"repository:{relative}:{category}:{name}"
                existing = db.scalar(
                    select(SharedResource.id).where(
                        SharedResource.project_id == project.id,
                        SharedResource.stable_key == key,
                    )
                )
                if existing:
                    continue
                db.add(
                    SharedResource(
                        project_id=project.id,
                        stable_key=key,
                        category=category,
                        name=name,
                        signature=signature,
                        description=f"从 {relative} 自动识别",
                        provider=relative,
                        source="repository",
                        implementation_status="implemented",
                    )
                )
                changed = True
    if changed:
        db.commit()


@router.post("/projects/{project_id}/shared", response_model=SharedResourceRead)
def create_shared(
    project_id: str,
    payload: SharedResourceWrite,
    db: Session = Depends(get_db),
) -> SharedResource:
    project_or_404(db, project_id)
    key = stable_key(payload)
    existing = db.scalar(
        select(SharedResource).where(
            SharedResource.project_id == project_id,
            SharedResource.stable_key == key,
        )
    )
    if existing:
        raise HTTPException(409, "共享目录中已存在相同条目")
    item = SharedResource(
        project_id=project_id,
        stable_key=key,
        **payload.model_dump(exclude={"stable_key"}),
    )
    db.add(item)
    db.commit()
    db.refresh(item)
    return item


@router.put("/shared/{resource_id}", response_model=SharedResourceRead)
def update_shared(
    resource_id: str,
    payload: SharedResourceWrite,
    db: Session = Depends(get_db),
) -> SharedResource:
    item = db.get(SharedResource, resource_id)
    if not item:
        raise HTTPException(404, "未找到共享条目")
    values = payload.model_dump(exclude={"stable_key"})
    for key, value in values.items():
        setattr(item, key, value)
    if payload.stable_key:
        item.stable_key = payload.stable_key
    db.commit()
    db.refresh(item)
    return item


@router.delete("/shared/{resource_id}", status_code=204)
def delete_shared(resource_id: str, db: Session = Depends(get_db)) -> None:
    item = db.get(SharedResource, resource_id)
    if not item:
        raise HTTPException(404, "未找到共享条目")
    db.delete(item)
    db.commit()


def create_expansion(db: Session, scope: DesignScope) -> DesignExpansionRun:
    existing = db.scalar(
        select(DesignExpansionRun).where(
            DesignExpansionRun.root_scope_id == scope.id,
            DesignExpansionRun.status.in_([JobStatus.queued, JobStatus.running]),
        )
    )
    if existing:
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
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    launch_expansion(run.id)
    return run


@router.get("/projects/{project_id}/expansions", response_model=list[DesignExpansionRead])
def list_expansions(
    project_id: str, db: Session = Depends(get_db)
) -> list[DesignExpansionRun]:
    project_or_404(db, project_id)
    return list(
        db.scalars(
            select(DesignExpansionRun)
            .where(DesignExpansionRun.project_id == project_id)
            .order_by(DesignExpansionRun.created_at.desc())
        ).all()
    )


@router.post("/expansions/{run_id}/retry", response_model=DesignExpansionRead)
def retry_expansion(run_id: str, db: Session = Depends(get_db)) -> DesignExpansionRun:
    run = db.get(DesignExpansionRun, run_id)
    if not run:
        raise HTTPException(404, "未找到递归设计任务")
    if run.status != JobStatus.failed:
        raise HTTPException(409, "只有失败的递归任务可以重试")
    run.status = JobStatus.queued
    run.failed_branches = []
    job = db.get(Job, run.job_id) if run.job_id else None
    if job:
        job.status = JobStatus.queued
        job.progress = 0
        job.error = None
        job.message = "递归设计重试已排队"
    db.commit()
    launch_expansion(run.id)
    return run
