import asyncio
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
    DesignEdge,
    DesignNode,
    DesignRevision,
    DesignScope,
    DesignStatus,
    Job,
    JobStatus,
    Project,
    ProjectBriefRevision,
    ProjectInitializationRun,
    ProjectPlanRevision,
    SharedCapability,
    TechnologyRoute,
)
from app.schemas import (
    DesignExportEdge,
    DesignExportNode,
    DesignExportScope,
    DirectoryEntry,
    JobRead,
    ProjectCreate,
    ProjectDesignExport,
    ProjectDesignGraphExport,
    ProjectDesignMetadata,
    ProjectInitializationRead,
    ProjectRead,
    ProjectUpdate,
    ScopeRead,
)
from app.services.action_requests import create_action_request, launch_action_request
from app.services.capabilities import capability_stable_key, find_capability
from app.services.design import create_intake, graph_snapshot
from app.services.initialization import (
    create_initialization,
    latest_initialization,
    launch_initialization,
)
from app.services.journey import start_project_journey
from app.services.repository_analysis import (
    create_repository_analysis,
    launch_repository_analysis,
)
from app.services.workspace import (
    ensure_git_branch,
    git_status,
    remove_transient_system_files,
    scan_repository,
)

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


def latest_revision_content(db: Session, model, project_id: str) -> dict | None:
    row = db.scalar(
        select(model)
        .where(model.project_id == project_id)
        .order_by(model.revision.desc(), model.created_at.desc())
    )
    return row.content if row else None


def design_status_value(value: str) -> DesignStatus:
    try:
        return DesignStatus(value)
    except ValueError:
        return DesignStatus.awaiting_approval


def project_design_export(db: Session, project: Project) -> ProjectDesignExport:
    technology = db.scalar(
        select(TechnologyRoute)
        .where(TechnologyRoute.project_id == project.id)
        .order_by(TechnologyRoute.revision.desc(), TechnologyRoute.created_at.desc())
    )
    capabilities = list(
        db.scalars(
            select(SharedCapability)
            .where(SharedCapability.project_id == project.id)
            .order_by(SharedCapability.category, SharedCapability.name)
        ).all()
    )
    scopes = list(
        db.scalars(
            select(DesignScope)
            .where(DesignScope.project_id == project.id)
            .order_by(DesignScope.depth, DesignScope.created_at)
        ).all()
    )
    return ProjectDesignExport(
        project=ProjectDesignMetadata(
            name=project.name,
            goal=project.goal,
            description=project.description,
        ),
        brief=latest_revision_content(db, ProjectBriefRevision, project.id),
        plan=latest_revision_content(db, ProjectPlanRevision, project.id),
        technology=technology.content if technology else None,
        technology_status=technology.status if technology else "draft",
        capabilities=[
            {
                "stable_key": item.stable_key,
                "category": item.category,
                "name": item.name,
                "summary": item.summary,
                "provider": item.provider,
                "source": item.source,
                "status": item.status,
                "implementation_status": item.implementation_status,
                "instructions": item.instructions or {},
            }
            for item in capabilities
        ],
        design=ProjectDesignGraphExport(
            scopes=[
                DesignExportScope(
                    export_id=scope.id,
                    parent_scope_export_id=scope.parent_scope_id,
                    source_node_export_id=scope.source_node_id,
                    name=scope.name,
                    depth=scope.depth,
                    status=scope.status.value,
                    revision=scope.revision,
                    viewport=scope.viewport,
                    implementation_status=scope.implementation_status,
                    nodes=[
                        DesignExportNode(
                            export_id=node.id,
                            key=node.node_key,
                            kind=node.kind,
                            label=node.label,
                            description=node.description,
                            details=node.details or {},
                            position=node.position or {},
                            parent_node_id=node.parent_node_id,
                            has_children=node.has_children,
                        )
                        for node in scope.nodes
                    ],
                    edges=[
                        DesignExportEdge(
                            source=edge.source_node_key,
                            target=edge.target_node_key,
                            label=edge.label,
                            kind=edge.kind,
                        )
                        for edge in scope.edges
                    ],
                )
                for scope in scopes
            ]
        ),
    )


def import_project_design(db: Session, project: Project, snapshot: ProjectDesignExport) -> None:
    if snapshot.brief:
        db.add(ProjectBriefRevision(project_id=project.id, revision=1, content=snapshot.brief))
    if snapshot.plan:
        db.add(ProjectPlanRevision(project_id=project.id, revision=1, content=snapshot.plan))
    if snapshot.technology:
        db.add(
            TechnologyRoute(
                project_id=project.id,
                revision=1,
                status=snapshot.technology_status,
                content=snapshot.technology.model_dump(),
            )
        )

    capabilities = list(
        db.scalars(
            select(SharedCapability).where(SharedCapability.project_id == project.id)
        ).all()
    )
    for payload_item in snapshot.capabilities:
        instructions = payload_item.instructions.model_dump()
        if find_capability(
            capabilities,
            payload_item.category,
            payload_item.name,
            instructions,
            provider=payload_item.provider,
            summary=payload_item.summary,
        ):
            continue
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

    scope_id_map: dict[str, str] = {}
    node_id_map: dict[str, str] = {}
    source_refs: list[tuple[DesignScope, str | None]] = []
    imported_scopes = sorted(
        enumerate(snapshot.design.scopes),
        key=lambda item: (item[1].depth, item[0]),
    )
    for index, scope_payload in imported_scopes:
        export_id = scope_payload.export_id or f"scope:{index}"
        parent_scope_id = (
            scope_id_map.get(scope_payload.parent_scope_export_id or "")
            if scope_payload.parent_scope_export_id
            else None
        )
        scope = DesignScope(
            project_id=project.id,
            parent_scope_id=parent_scope_id,
            source_node_id=None,
            name=scope_payload.name,
            depth=scope_payload.depth,
            status=design_status_value(scope_payload.status),
            revision=max(1, scope_payload.revision),
            viewport=scope_payload.viewport,
            implementation_status=scope_payload.implementation_status,
        )
        db.add(scope)
        db.flush()
        scope_id_map[export_id] = scope.id
        source_refs.append((scope, scope_payload.source_node_export_id))
        for node_payload in scope_payload.nodes:
            node = DesignNode(
                node_key=node_payload.key,
                kind=node_payload.kind,
                label=node_payload.label,
                description=node_payload.description,
                details=node_payload.details,
                position=node_payload.position,
                parent_node_id=node_payload.parent_node_id,
                has_children=node_payload.has_children,
            )
            scope.nodes.append(node)
            db.flush()
            node_export_id = node_payload.export_id or f"{export_id}:node:{node_payload.key}"
            node_id_map[node_export_id] = node.id
        for edge_payload in scope_payload.edges:
            scope.edges.append(
                DesignEdge(
                    source_node_key=edge_payload.source,
                    target_node_key=edge_payload.target,
                    label=edge_payload.label,
                    kind=edge_payload.kind,
                )
            )
    for scope, source_export_id in source_refs:
        if source_export_id:
            scope.source_node_id = node_id_map.get(source_export_id)
    db.flush()
    for scope in db.scalars(select(DesignScope).where(DesignScope.project_id == project.id)).all():
        db.add(
            DesignRevision(
                scope_id=scope.id,
                revision=scope.revision,
                reason="导入设计快照",
                snapshot=graph_snapshot(scope),
            )
        )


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
    initial_branch: str | None = None
    if payload.kind == "existing":
        if not path.is_dir():
            raise HTTPException(400, "要导入的项目目录不存在")
    else:
        path.mkdir(parents=True, exist_ok=True)
        remove_transient_system_files(path)
        if any(path.iterdir()):
            raise HTTPException(409, "新项目目录不是空目录")
        initial_branch = ensure_git_branch(path, slug)
    project = Project(
        name=payload.name,
        slug=slug,
        goal=payload.goal,
        description=payload.description,
        path=str(path),
        kind=payload.kind,
        git_branch=initial_branch,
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
    if payload.design_import:
        import_project_design(db, project, payload.design_import)
        extraction = None
        created = False
    else:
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
    if created and extraction:
        launch_action_request(extraction.id)
    if project.kind == "existing":
        run = create_repository_analysis(db, project)
        launch_repository_analysis(run.id)
    elif project.kind == "new" and not payload.design_import:
        # 项目创建后自动推进：以非阻塞后台任务串联 intake / 根架构生成，
        # 让用户无需手动点击 intake。orchestrator 内部容错，单步失败不影响创建响应。
        asyncio.create_task(start_project_journey(project.id))
    return project


@router.get("/projects/{project_id}/design-export", response_model=ProjectDesignExport)
def export_project_design(project_id: str, db: Session = Depends(get_db)) -> ProjectDesignExport:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "未找到项目")
    return project_design_export(db, project)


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
    parent_replacements: dict[str, str] | None = None,
) -> tuple[dict[str, str | None], dict[str, int], list[DesignScope]]:
    parent_replacements = parent_replacements or {}
    node_by_id = {node.id: node for scope in scopes for node in scope.nodes}
    node_by_scope_key = {
        (node.scope_id, node.node_key): node for scope in scopes for node in scope.nodes
    }
    scope_by_source_node_id = {
        scope.source_node_id: scope for scope in scopes if scope.source_node_id
    }
    scopes_by_id = {scope.id: scope for scope in scopes}
    display_parents: dict[str, str | None] = {}

    def visible_parent(parent_id: str | None) -> str | None:
        seen: set[str] = set()
        while parent_id and parent_id in parent_replacements and parent_id not in seen:
            seen.add(parent_id)
            parent_id = parent_replacements[parent_id]
        return parent_id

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
        display_parents[scope.id] = visible_parent(display_parent_id)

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


def unique_display_scopes_with_replacements(
    scopes: list[DesignScope],
) -> tuple[list[DesignScope], dict[str, str]]:
    display_parents, _, ordered = scope_display_metadata(scopes)
    result: list[DesignScope] = []
    seen: set[tuple[str | None, str | None]] = set()
    display_seen: dict[tuple[str | None, str], int] = {}
    replacements: dict[str, str] = {}
    for scope in ordered:
        key = (scope.parent_scope_id, scope.source_node_id)
        if scope.source_node_id and key in seen:
            existing = next(
                (
                    item
                    for item in result
                    if item.parent_scope_id == scope.parent_scope_id
                    and item.source_node_id == scope.source_node_id
                ),
                None,
            )
            if existing:
                replacements[scope.id] = existing.id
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
                    replacements[existing.id] = scope.id
                    result[existing_index] = scope
                else:
                    replacements[scope.id] = existing.id
                continue
            display_seen[display_key] = len(result)
        result.append(scope)
    return result, replacements


def unique_display_scopes(scopes: list[DesignScope]) -> list[DesignScope]:
    result, _ = unique_display_scopes_with_replacements(scopes)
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
    scopes, parent_replacements = unique_display_scopes_with_replacements(scopes)
    display_parents, display_depths, ordered = scope_display_metadata(scopes, parent_replacements)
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
