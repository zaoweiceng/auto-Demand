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
    DesignNode,
    DesignScope,
    Job,
    JobStatus,
    Project,
    ProjectBriefRevision,
    ProjectInitializationRun,
    ProjectPlanRevision,
    SharedCapability,
)
from app.schemas import (
    DirectoryEntry,
    JobRead,
    ProjectCreate,
    ProjectInitializationRead,
    ProjectRead,
    ProjectUpdate,
    ScopeRead,
)
from app.services.action_requests import create_action_request, launch_action_request
from app.services.capabilities import capability_stable_key, find_capability
from app.services.design import create_intake
from app.services.initialization import (
    create_initialization,
    latest_initialization,
    launch_initialization,
)
from app.services.repository_analysis import (
    create_repository_analysis,
    launch_repository_analysis,
)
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
async def create_project(payload: ProjectCreate, db: Session = Depends(get_db)) -> Project:
    if payload.kind == "new" and not payload.goal.strip():
        raise HTTPException(422, "创建新项目必须填写项目目标")
    slug = unique_slug(db, payload.name)
    path = Path(payload.path).expanduser() if payload.path else projects_root(db) / slug
    path = path.resolve()
    if payload.kind == "existing":
        if not path.is_dir():
            raise HTTPException(400, "要导入的项目目录不存在")
    else:
        if path.exists() and any(path.iterdir()):
            raise HTTPException(409, "新项目目录不是空目录")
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
    db.flush()
    capabilities: list[SharedCapability] = []
    for payload_item in payload.capabilities:
        instructions = payload_item.instructions.model_dump()
        if find_capability(
            capabilities,
            payload_item.category,
            payload_item.name,
            instructions,
            provider=payload_item.provider,
            summary=payload_item.summary,
        ):
            raise HTTPException(409, f"重复的共享能力：{payload_item.name}")
        values = payload_item.model_dump(exclude={"stable_key"})
        values["instructions"] = instructions
        capability = SharedCapability(
            project_id=project.id,
            stable_key=capability_stable_key(
                payload_item.category,
                payload_item.name,
                instructions,
            ),
            **values,
        )
        db.add(capability)
        capabilities.append(capability)
    extraction, created = create_action_request(
        db,
        project_id=project.id,
        action_type="capability_extraction",
        target_type="project",
        target_id=project.id,
        idempotency_key=f"project-create:{project.id}",
        payload={},
        message="正在从项目描述中提取外部能力候选",
    )
    db.commit()
    db.refresh(project)
    if created:
        launch_action_request(extraction.id)
    if project.kind == "existing":
        run = create_repository_analysis(db, project)
        launch_repository_analysis(run.id)
    return project


@router.get("/projects/{project_id}", response_model=ProjectRead)
def read_project(project_id: str, db: Session = Depends(get_db)) -> Project:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "未找到项目")
    return project


@router.get(
    "/projects/{project_id}/initialization",
    response_model=ProjectInitializationRead,
)
def read_project_initialization(
    project_id: str,
    db: Session = Depends(get_db),
) -> ProjectInitializationRun:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "未找到项目")
    run = latest_initialization(db, project.id)
    if not run:
        raise HTTPException(404, "项目尚未执行初始化")
    return run


@router.post(
    "/projects/{project_id}/initialize",
    response_model=ProjectInitializationRead,
)
async def initialize_project(
    project_id: str,
    db: Session = Depends(get_db),
) -> ProjectInitializationRun:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "未找到项目")
    try:
        run = create_initialization(db, project)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    launch_initialization(run.id)
    return run


@router.patch("/projects/{project_id}", response_model=ProjectRead)
def update_project(
    project_id: str,
    payload: ProjectUpdate,
    db: Session = Depends(get_db),
) -> Project:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "未找到项目")
    for key, value in payload.model_dump(exclude_none=True).items():
        setattr(project, key, value)
    db.commit()
    db.refresh(project)
    return project


@router.delete("/projects/{project_id}", status_code=204)
def delete_project(project_id: str, db: Session = Depends(get_db)) -> None:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "未找到项目")
    db.delete(project)
    db.commit()


@router.post("/projects/{project_id}/intake", response_model=JobRead)
async def generate_intake(project_id: str, db: Session = Depends(get_db)) -> Job:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "未找到项目")
    job = Job(
        project_id=project.id,
        kind="intake",
        status=JobStatus.running,
        progress=10,
        message="正在细化项目需求",
    )
    db.add(job)
    db.commit()
    try:
        brief, plan, technology = await create_intake(db, project)
        job.status = JobStatus.completed
        job.progress = 100
        job.message = "项目简报与实施计划已生成"
        job.result = {
            "brief": brief.model_dump(),
            "plan": plan.model_dump(),
            "technology": technology.model_dump(),
        }
    except Exception as exc:
        job.status = JobStatus.failed
        job.error = str(exc)
        job.message = "项目需求细化失败"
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


def scope_sort_key(
    scope: DesignScope,
    node_by_id: dict[str, DesignNode],
) -> tuple[float, float, str]:
    source_node = node_by_id.get(scope.source_node_id or "")
    if source_node:
        position = source_node.position or {}
        return (
            float(position.get("y", 0)),
            float(position.get("x", 0)),
            source_node.label,
        )
    return (0, 0, scope.name)


def scope_display_metadata(
    scopes: list[DesignScope],
) -> tuple[dict[str, str | None], dict[str, int], list[DesignScope]]:
    node_by_id = {node.id: node for scope in scopes for node in scope.nodes}
    node_by_scope_key = {
        (node.scope_id, node.node_key): node for scope in scopes for node in scope.nodes
    }
    scope_by_source_node_id = {
        scope.source_node_id: scope for scope in scopes if scope.source_node_id
    }
    scopes_by_id = {scope.id: scope for scope in scopes}
    display_parents: dict[str, str | None] = {}
    for scope in scopes:
        display_parent_id = scope.parent_scope_id
        source_node = node_by_id.get(scope.source_node_id or "")
        if source_node and source_node.parent_node_id:
            container_node = node_by_scope_key.get(
                (source_node.scope_id, source_node.parent_node_id)
            )
            container_scope = (
                scope_by_source_node_id.get(container_node.id) if container_node else None
            )
            if container_scope:
                display_parent_id = container_scope.id
        display_parents[scope.id] = display_parent_id

    display_depths: dict[str, int] = {}

    def display_depth(scope_id: str, seen: set[str] | None = None) -> int:
        if scope_id in display_depths:
            return display_depths[scope_id]
        seen = seen or set()
        if scope_id in seen:
            display_depths[scope_id] = scopes_by_id[scope_id].depth
            return display_depths[scope_id]
        parent_id = display_parents.get(scope_id)
        if parent_id and parent_id in scopes_by_id:
            depth = display_depth(parent_id, seen | {scope_id}) + 1
        else:
            depth = 0
        display_depths[scope_id] = depth
        return depth

    for scope in scopes:
        display_depth(scope.id)

    children: dict[str | None, list[DesignScope]] = {}
    for scope in scopes:
        parent_id = display_parents[scope.id]
        if parent_id not in scopes_by_id:
            parent_id = None
        children.setdefault(parent_id, []).append(scope)
    for siblings in children.values():
        siblings.sort(key=lambda item: scope_sort_key(item, node_by_id))

    ordered: list[DesignScope] = []
    seen: set[str] = set()

    def append_branch(parent_id: str | None) -> None:
        for scope in children.get(parent_id, []):
            if scope.id in seen:
                continue
            seen.add(scope.id)
            ordered.append(scope)
            append_branch(scope.id)

    append_branch(None)
    for scope in scopes:
        if scope.id not in seen:
            ordered.append(scope)
    return display_parents, display_depths, ordered


def unique_display_scopes(scopes: list[DesignScope]) -> list[DesignScope]:
    display_parents, _, ordered = scope_display_metadata(scopes)
    result: list[DesignScope] = []
    seen: set[tuple[str | None, str | None]] = set()
    display_seen: dict[tuple[str | None, str], int] = {}
    for scope in ordered:
        key = (scope.parent_scope_id, scope.source_node_id)
        if scope.source_node_id and key in seen:
            continue
        seen.add(key)
        if scope.source_node_id:
            display_key = (display_parents.get(scope.id), scope.name)
            existing_index = display_seen.get(display_key)
            if existing_index is not None:
                existing = result[existing_index]
                existing_reparented = display_parents.get(existing.id) != existing.parent_scope_id
                current_reparented = display_parents.get(scope.id) != scope.parent_scope_id
                if current_reparented and not existing_reparented:
                    result[existing_index] = scope
                continue
            display_seen[display_key] = len(result)
        result.append(scope)
    return result


@router.get("/projects/{project_id}/scopes", response_model=list[ScopeRead])
def list_project_scopes(project_id: str, db: Session = Depends(get_db)) -> list[ScopeRead]:
    scopes = list(
        db.scalars(
            select(DesignScope)
            .where(DesignScope.project_id == project_id)
            .order_by(DesignScope.depth, DesignScope.created_at)
        ).all()
    )
    scopes = unique_display_scopes(scopes)
    display_parents, display_depths, ordered = scope_display_metadata(scopes)
    return [
        ScopeRead.model_validate(scope).model_copy(
            update={
                "display_parent_scope_id": display_parents[scope.id],
                "display_depth": display_depths[scope.id],
            }
        )
        for scope in ordered
    ]


@router.get("/projects/{project_id}/git/status")
def project_git_status(project_id: str, db: Session = Depends(get_db)) -> dict:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "未找到项目")
    return git_status(Path(project.path))


@router.get("/filesystem/directories", response_model=list[DirectoryEntry])
def list_directories(
    path: str | None = Query(default=None),
    db: Session = Depends(get_db),
) -> list[DirectoryEntry]:
    root = Path(path).expanduser().resolve() if path else projects_root(db)
    if not root.is_dir():
        raise HTTPException(404, "未找到目录")
    return [
        DirectoryEntry(
            name=entry.name,
            path=str(entry),
            is_git_repository=(entry / ".git").is_dir(),
        )
        for entry in sorted(root.iterdir(), key=lambda item: item.name.lower())
        if entry.is_dir() and not entry.name.startswith(".")
    ]
