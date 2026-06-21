from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import (
    ChangeSetPlanRevision,
    DesignScope,
    ImplementationBatch,
    ImplementationCommandApproval,
    ImplementationRun,
    Project,
    ProjectChangeSet,
)
from app.schemas import (
    ChangeSetPlanRevision as ChangeSetPlanRevisionRequest,
)
from app.schemas import (
    ChangeSetPlanRevisionRead,
    ImplementationBatchPreviewRequest,
    ImplementationBatchRead,
    ProjectChangeSetPreview,
    ProjectChangeSetRead,
)
from app.services.change_sets import (
    apply_design_snapshot,
    checkout_change_set,
    create_change_set_preview,
    expand_recursive_changes,
)
from app.services.design import redesign_scope
from app.services.implementation import plan_fingerprint

router = APIRouter(tags=["change-sets"])


@router.get(
    "/projects/{project_id}/change-sets",
    response_model=list[ProjectChangeSetRead],
)
def list_change_sets(
    project_id: str,
    db: Session = Depends(get_db),
) -> list[ProjectChangeSet]:
    return list(
        db.scalars(
            select(ProjectChangeSet)
            .where(ProjectChangeSet.project_id == project_id)
            .order_by(ProjectChangeSet.created_at.desc())
        ).all()
    )


@router.post(
    "/projects/{project_id}/change-sets/preview",
    response_model=ProjectChangeSetRead,
)
async def preview_change_set(
    project_id: str,
    payload: ProjectChangeSetPreview,
    db: Session = Depends(get_db),
) -> ProjectChangeSet:
    project = db.get(Project, project_id)
    scope = db.get(DesignScope, payload.scope_id)
    if not project or not scope or scope.project_id != project.id:
        raise HTTPException(404, "未找到项目或设计层级")
    if scope.status.value == "implementing":
        raise HTTPException(409, "当前层级正在实现，暂时不能修改设计")
    nodes = payload.nodes
    edges = payload.edges
    if nodes is None or edges is None:
        if not payload.instruction.strip():
            raise HTTPException(422, "自然语言变更必须填写指令")
        architecture = await redesign_scope(
            db,
            project,
            scope,
            payload.instruction,
            False,
        )
        nodes = architecture.nodes
        edges = architecture.edges
    try:
        return create_change_set_preview(
            db,
            project,
            scope,
            nodes=nodes,
            edges=edges,
            viewport=payload.viewport,
            instruction=payload.instruction,
            source=payload.source,
        )
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/change-sets/{change_set_id}/apply", response_model=ProjectChangeSetRead)
async def apply_change_set(
    change_set_id: str,
    db: Session = Depends(get_db),
) -> ProjectChangeSet:
    change_set = db.get(ProjectChangeSet, change_set_id)
    if not change_set:
        raise HTTPException(404, "未找到变更集")
    if change_set.status != "draft":
        raise HTTPException(409, "只有草稿变更集可以应用")
    project = db.get(Project, change_set.project_id)
    if not project:
        raise HTTPException(404, "未找到项目")
    try:
        await expand_recursive_changes(db, project, change_set)
        apply_design_snapshot(db, project, change_set)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(409, str(exc)) from exc
    db.refresh(change_set)
    return change_set


@router.post(
    "/projects/{project_id}/change-sets/{change_set_id}/checkout",
    response_model=ProjectChangeSetRead,
)
def checkout(
    project_id: str,
    change_set_id: str,
    db: Session = Depends(get_db),
) -> ProjectChangeSet:
    project = db.get(Project, project_id)
    change_set = db.get(ProjectChangeSet, change_set_id)
    if not project or not change_set:
        raise HTTPException(404, "未找到项目或变更集")
    try:
        return checkout_change_set(db, project, change_set)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post(
    "/change-sets/{change_set_id}/implementation-plan",
    response_model=ChangeSetPlanRevisionRead,
)
async def generate_change_set_plan(
    change_set_id: str,
    payload: ChangeSetPlanRevisionRequest,
    db: Session = Depends(get_db),
) -> ChangeSetPlanRevision:
    change_set = db.get(ProjectChangeSet, change_set_id)
    if not change_set:
        raise HTTPException(404, "未找到变更集")
    project = db.get(Project, change_set.project_id)
    if not project or project.current_change_set_id != change_set.id:
        raise HTTPException(409, "只有当前项目版本可以生成实现计划")
    root_scope_id = change_set.impact_analysis.get("root_scope_id")
    if not root_scope_id:
        raise HTTPException(409, "变更集没有可生成计划的根层级")
    from app.routers.implementations import preview_implementation_batch

    batch = await preview_implementation_batch(
        root_scope_id,
        ImplementationBatchPreviewRequest(instruction=payload.instruction),
        db,
    )
    batch_row = db.get(ImplementationBatch, batch.id)
    if batch_row and batch_row.change_set_id != change_set.id:
        batch_row.change_set_id = change_set.id
        db.commit()
    plan_revision = db.scalar(
        select(ChangeSetPlanRevision)
        .where(ChangeSetPlanRevision.change_set_id == change_set.id)
        .order_by(ChangeSetPlanRevision.revision.desc())
    )
    if not plan_revision:
        raise HTTPException(500, "实现计划版本保存失败")
    return plan_revision


@router.get(
    "/change-sets/{change_set_id}/implementation-plans",
    response_model=list[ChangeSetPlanRevisionRead],
)
def list_change_set_plans(
    change_set_id: str,
    db: Session = Depends(get_db),
) -> list[ChangeSetPlanRevision]:
    return list(
        db.scalars(
            select(ChangeSetPlanRevision)
            .where(ChangeSetPlanRevision.change_set_id == change_set_id)
            .order_by(ChangeSetPlanRevision.revision.desc())
        ).all()
    )


@router.post(
    "/change-set-plan-revisions/{revision_id}/checkout",
    response_model=ImplementationBatchRead,
)
def checkout_change_set_plan(
    revision_id: str,
    db: Session = Depends(get_db),
) -> ImplementationBatchRead:
    revision = db.get(ChangeSetPlanRevision, revision_id)
    if not revision:
        raise HTTPException(404, "未找到实现计划版本")
    change_set = db.get(ProjectChangeSet, revision.change_set_id)
    if not change_set:
        raise HTTPException(404, "未找到所属变更集")
    project = db.get(Project, change_set.project_id)
    if not project or project.current_change_set_id != change_set.id:
        raise HTTPException(409, "只能切换当前项目版本的实现计划")
    batch_id = str(revision.plan.get("id") or "")
    batch = db.get(ImplementationBatch, batch_id)
    if not batch or batch.change_set_id != change_set.id:
        raise HTTPException(409, "该实现计划对应的批次已不可用")
    if batch.status != "draft":
        raise HTTPException(409, "已提交执行的计划不能切换版本")
    runs = {
        run.id: run
        for run in db.scalars(
            select(ImplementationRun).where(ImplementationRun.batch_id == batch.id)
        ).all()
    }
    for task in revision.plan.get("tasks", []):
        run_data = task.get("run", {})
        run = runs.get(str(run_data.get("id") or ""))
        if not run:
            continue
        run.plan = dict(run_data.get("plan") or {})
        run.summary = str(run_data.get("summary") or "")
        run.plan_fingerprint = plan_fingerprint(run.plan)
        for approval in db.scalars(
            select(ImplementationCommandApproval).where(
                ImplementationCommandApproval.implementation_id == run.id,
                ImplementationCommandApproval.status == "pending",
            )
        ).all():
            approval.status = "stale"
    change_set.current_plan_revision_id = revision.id
    change_set.implementation_plan = revision.plan
    change_set.implementation_plan_revision = revision.revision
    db.commit()
    from app.routers.implementations import serialize_implementation_batch

    return serialize_implementation_batch(db, batch)
