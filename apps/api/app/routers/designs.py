from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import DesignNode, DesignRevision, DesignScope, Project
from app.schemas import (
    ApprovalRequest,
    ArchitecturePayload,
    EdgePayload,
    EdgeRead,
    GenerateScopeRequest,
    NodePayload,
    NodeRead,
    RedesignRequest,
    ScopeGraph,
    ScopeGraphUpdate,
    ScopeRead,
)
from app.services.design import (
    approve_scope,
    breadcrumbs,
    generate_scope,
    redesign_scope,
    update_scope,
)

router = APIRouter(tags=["design"])


def get_scope_or_404(db: Session, scope_id: str) -> DesignScope:
    scope = db.get(DesignScope, scope_id)
    if not scope:
        raise HTTPException(404, "Design scope not found")
    return scope


@router.post("/projects/{project_id}/scopes/generate", response_model=ScopeRead)
async def generate_root_scope(project_id: str, db: Session = Depends(get_db)) -> DesignScope:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "Project not found")
    existing = db.scalar(
        select(DesignScope).where(
            DesignScope.project_id == project_id,
            DesignScope.parent_scope_id.is_(None),
        )
    )
    if existing:
        return existing
    try:
        return await generate_scope(db, project)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/scopes/{scope_id}/generate", response_model=ScopeRead)
async def generate_child_scope(
    scope_id: str,
    payload: GenerateScopeRequest,
    db: Session = Depends(get_db),
) -> DesignScope:
    parent = get_scope_or_404(db, scope_id)
    project = db.get(Project, parent.project_id)
    if not project:
        raise HTTPException(404, "Project not found")
    if not payload.source_node_key:
        raise HTTPException(400, "source_node_key is required for child scopes")
    node = db.scalar(
        select(DesignNode).where(
            DesignNode.scope_id == parent.id,
            DesignNode.node_key == payload.source_node_key,
        )
    )
    if not node:
        raise HTTPException(404, "Source node not found")
    existing = db.scalar(
        select(DesignScope).where(
            DesignScope.parent_scope_id == parent.id,
            DesignScope.source_node_id == node.id,
        )
    )
    if existing:
        return existing
    try:
        return await generate_scope(db, project, parent, node)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/scopes/{scope_id}", response_model=ScopeGraph)
def read_scope(scope_id: str, db: Session = Depends(get_db)) -> ScopeGraph:
    scope = get_scope_or_404(db, scope_id)
    return ScopeGraph(
        scope=ScopeRead.model_validate(scope),
        nodes=[NodeRead.model_validate(node) for node in scope.nodes],
        edges=[EdgeRead.model_validate(edge) for edge in scope.edges],
        breadcrumbs=[
            ScopeRead.model_validate(item) for item in breadcrumbs(db, scope)
        ],
    )


@router.put("/scopes/{scope_id}", response_model=ScopeGraph)
def save_scope(
    scope_id: str,
    payload: ScopeGraphUpdate,
    db: Session = Depends(get_db),
) -> ScopeGraph:
    scope = get_scope_or_404(db, scope_id)
    update_scope(db, scope, payload)
    return read_scope(scope.id, db)


@router.post("/scopes/{scope_id}/approve", response_model=ScopeRead)
def approve(
    scope_id: str,
    payload: ApprovalRequest,
    db: Session = Depends(get_db),
) -> DesignScope:
    scope = get_scope_or_404(db, scope_id)
    try:
        return approve_scope(db, scope, payload.note)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/scopes/{scope_id}/redesign", response_model=ArchitecturePayload)
async def redesign(
    scope_id: str,
    payload: RedesignRequest,
    db: Session = Depends(get_db),
) -> ArchitecturePayload:
    scope = get_scope_or_404(db, scope_id)
    project = db.get(Project, scope.project_id)
    if not project:
        raise HTTPException(404, "Project not found")
    try:
        return await redesign_scope(db, project, scope, payload.instruction, payload.apply)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.get("/scopes/{scope_id}/revisions")
def list_revisions(scope_id: str, db: Session = Depends(get_db)) -> list[dict]:
    get_scope_or_404(db, scope_id)
    rows = db.scalars(
        select(DesignRevision)
        .where(DesignRevision.scope_id == scope_id)
        .order_by(DesignRevision.revision.desc(), DesignRevision.created_at.desc())
    ).all()
    return [
        {
            "id": row.id,
            "revision": row.revision,
            "reason": row.reason,
            "snapshot": row.snapshot,
            "created_at": row.created_at,
        }
        for row in rows
    ]


@router.post("/scopes/{scope_id}/revisions/{revision_id}/restore", response_model=ScopeGraph)
def restore_revision(
    scope_id: str,
    revision_id: str,
    db: Session = Depends(get_db),
) -> ScopeGraph:
    scope = get_scope_or_404(db, scope_id)
    revision = db.get(DesignRevision, revision_id)
    if not revision or revision.scope_id != scope.id:
        raise HTTPException(404, "Revision not found")
    snapshot = revision.snapshot
    nodes = [
        NodePayload(
            key=node["key"],
            kind=node["kind"],
            label=node["label"],
            description=node.get("description", ""),
            details=node.get("details", {}),
            position=node.get("position", {}),
            parent_node_id=node.get("parent_node_id"),
            has_children=node.get("has_children", False),
        )
        for node in snapshot["nodes"]
    ]
    edges = [
        EdgePayload(
            source=edge["source"],
            target=edge["target"],
            label=edge.get("label", ""),
            kind=edge.get("kind", "dependency"),
        )
        for edge in snapshot["edges"]
    ]
    update_scope(
        db,
        scope,
        ScopeGraphUpdate(nodes=nodes, edges=edges, reason=f"restore revision {revision.revision}"),
    )
    return read_scope(scope.id, db)
