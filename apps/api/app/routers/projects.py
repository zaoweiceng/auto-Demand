import re
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_db
from app.events import event_bus
from app.models import (
    AppSetting,
    DesignScope,
    Job,
    JobStatus,
    Project,
    ProjectBriefRevision,
    ProjectPlanRevision,
)
from app.schemas import (
    DirectoryEntry,
    JobRead,
    ProjectCreate,
    ProjectRead,
    ProjectUpdate,
    ScopeRead,
)
from app.services.design import create_intake
from app.services.workspace import git_status, run_git, scan_repository

router = APIRouter(tags=["projects"])


def slugify(value: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff]+", "-", value.strip().lower()).strip("-")
    return slug or "project"


def unique_slug(db: Session, name: str) -> str:
    base = slugify(name)
    slug = base
    counter = 2
    while db.scalar(select(Project.id).where(Project.slug == slug)):
        slug = f"{base}-{counter}"
        counter += 1
    return slug


def projects_root(db: Session) -> Path:
    row = db.get(AppSetting, "default_projects_root")
    value = row.value if row else str(get_settings().default_projects_root)
    root = Path(value).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


@router.get("/projects", response_model=list[ProjectRead])
def list_projects(db: Session = Depends(get_db)) -> list[Project]:
    return list(db.scalars(select(Project).order_by(Project.updated_at.desc())).all())


@router.post("/projects", response_model=ProjectRead)
def create_project(payload: ProjectCreate, db: Session = Depends(get_db)) -> Project:
    slug = unique_slug(db, payload.name)
    path = Path(payload.path).expanduser() if payload.path else projects_root(db) / slug
    path = path.resolve()
    if payload.kind == "existing":
        if not path.is_dir():
            raise HTTPException(400, "Existing project directory does not exist")
    else:
        if path.exists() and any(path.iterdir()):
            raise HTTPException(409, "New project directory is not empty")
        path.mkdir(parents=True, exist_ok=True)
        if not (path / ".git").exists():
            run_git(path, "init")
    project = Project(
        name=payload.name,
        slug=slug,
        goal=payload.goal,
        description=payload.description,
        path=str(path),
        kind=payload.kind,
        share_repository_context=payload.share_repository_context,
        scan_summary=scan_repository(path),
    )
    db.add(project)
    db.commit()
    db.refresh(project)
    return project


@router.get("/projects/{project_id}", response_model=ProjectRead)
def read_project(project_id: str, db: Session = Depends(get_db)) -> Project:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "Project not found")
    return project


@router.patch("/projects/{project_id}", response_model=ProjectRead)
def update_project(
    project_id: str,
    payload: ProjectUpdate,
    db: Session = Depends(get_db),
) -> Project:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "Project not found")
    for key, value in payload.model_dump(exclude_none=True).items():
        setattr(project, key, value)
    db.commit()
    db.refresh(project)
    return project


@router.delete("/projects/{project_id}", status_code=204)
def delete_project(project_id: str, db: Session = Depends(get_db)) -> None:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "Project not found")
    db.delete(project)
    db.commit()


@router.post("/projects/{project_id}/intake", response_model=JobRead)
async def generate_intake(project_id: str, db: Session = Depends(get_db)) -> Job:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "Project not found")
    job = Job(
        project_id=project.id,
        kind="intake",
        status=JobStatus.running,
        progress=10,
        message="Refining project requirements",
    )
    db.add(job)
    db.commit()
    try:
        brief, plan = await create_intake(db, project)
        job.status = JobStatus.completed
        job.progress = 100
        job.message = "Project brief and plan generated"
        job.result = {"brief": brief.model_dump(), "plan": plan.model_dump()}
    except Exception as exc:
        job.status = JobStatus.failed
        job.error = str(exc)
        job.message = "Project intake failed"
    db.commit()
    db.refresh(job)
    await event_bus.publish(
        {
            "type": "job.updated",
            "job": JobRead.model_validate(job).model_dump(mode="json"),
        }
    )
    return job


@router.get("/projects/{project_id}/intake")
def latest_intake(project_id: str, db: Session = Depends(get_db)) -> dict:
    brief = db.scalar(
        select(ProjectBriefRevision)
        .where(ProjectBriefRevision.project_id == project_id)
        .order_by(ProjectBriefRevision.revision.desc())
    )
    plan = db.scalar(
        select(ProjectPlanRevision)
        .where(ProjectPlanRevision.project_id == project_id)
        .order_by(ProjectPlanRevision.revision.desc())
    )
    return {"brief": brief.content if brief else None, "plan": plan.content if plan else None}


@router.get("/projects/{project_id}/scopes", response_model=list[ScopeRead])
def list_project_scopes(project_id: str, db: Session = Depends(get_db)) -> list[DesignScope]:
    return list(
        db.scalars(
            select(DesignScope)
            .where(DesignScope.project_id == project_id)
            .order_by(DesignScope.depth, DesignScope.created_at)
        ).all()
    )


@router.get("/projects/{project_id}/git/status")
def project_git_status(project_id: str, db: Session = Depends(get_db)) -> dict:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "Project not found")
    return git_status(Path(project.path))


@router.get("/filesystem/directories", response_model=list[DirectoryEntry])
def list_directories(
    path: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> list[DirectoryEntry]:
    root = Path(path).expanduser().resolve() if path else projects_root(db)
    if not root.is_dir():
        raise HTTPException(404, "Directory not found")
    return [
        DirectoryEntry(
            name=entry.name,
            path=str(entry),
            is_git_repository=(entry / ".git").is_dir(),
        )
        for entry in sorted(root.iterdir(), key=lambda item: item.name.lower())
        if entry.is_dir() and not entry.name.startswith(".")
    ]
