from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Job, JobStatus, Project, RepositoryAnalysisRun
from app.schemas import RepositoryAnalysisRead, RepositoryAnalysisRetryRequest
from app.services.repository_analysis import (
    create_repository_analysis,
    launch_repository_analysis,
    provider_ready,
)

router = APIRouter(tags=["repository-analysis"])


def analysis_or_404(db: Session, run_id: str) -> RepositoryAnalysisRun:
    run = db.get(RepositoryAnalysisRun, run_id)
    if not run:
        raise HTTPException(404, "未找到仓库解析任务")
    return run


@router.get(
    "/projects/{project_id}/repository-analysis",
    response_model=RepositoryAnalysisRead | None,
)
def latest_repository_analysis(
    project_id: str,
    db: Session = Depends(get_db),
) -> RepositoryAnalysisRun | None:
    if not db.get(Project, project_id):
        raise HTTPException(404, "未找到项目")
    return db.scalar(
        select(RepositoryAnalysisRun)
        .where(RepositoryAnalysisRun.project_id == project_id)
        .order_by(RepositoryAnalysisRun.created_at.desc())
    )


@router.post(
    "/projects/{project_id}/repository-analysis",
    response_model=RepositoryAnalysisRead,
)
async def start_repository_analysis(
    project_id: str,
    db: Session = Depends(get_db),
) -> RepositoryAnalysisRun:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "未找到项目")
    if project.kind != "existing":
        raise HTTPException(409, "只有导入的已有项目可以执行仓库解析")
    run = create_repository_analysis(db, project)
    launch_repository_analysis(run.id)
    return run


@router.post(
    "/repository-analyses/{run_id}/retry",
    response_model=RepositoryAnalysisRead,
)
async def retry_repository_analysis(
    run_id: str,
    payload: RepositoryAnalysisRetryRequest = Body(
        default_factory=RepositoryAnalysisRetryRequest
    ),
    db: Session = Depends(get_db),
) -> RepositoryAnalysisRun:
    run = analysis_or_404(db, run_id)
    if run.status not in {"failed", "interrupted", "completed"}:
        raise HTTPException(409, "当前仓库解析任务不能重试")
    run.status = "queued"
    run.progress = 0
    run.message = (
        f"已选择 {len(payload.branch_ids)} 个失败分支，仓库解析重新排队"
        if payload.branch_ids
        else "仓库解析重新排队"
    )
    if payload.branch_ids:
        snapshot = dict(run.evidence_snapshot or {})
        snapshot["retry_branch_ids"] = payload.branch_ids
        run.evidence_snapshot = snapshot
    else:
        run.failed_branches = []
        snapshot = dict(run.evidence_snapshot or {})
        snapshot.pop("retry_branch_ids", None)
        run.evidence_snapshot = snapshot
    job = db.get(Job, run.job_id) if run.job_id else None
    if job:
        job.status = JobStatus.queued
        job.progress = 0
        job.message = run.message
        job.error = None
    db.commit()
    db.refresh(run)
    launch_repository_analysis(run.id)
    return run


@router.post(
    "/repository-analyses/{run_id}/resume",
    response_model=RepositoryAnalysisRead,
)
async def resume_repository_analysis(
    run_id: str,
    db: Session = Depends(get_db),
) -> RepositoryAnalysisRun:
    run = analysis_or_404(db, run_id)
    if run.status not in {"waiting_for_model", "interrupted", "static_ready"}:
        raise HTTPException(409, "当前仓库解析任务不能恢复")
    if run.status == "waiting_for_model" and not provider_ready(db):
        raise HTTPException(409, "请先配置可用的大模型服务")
    run.status = "static_ready" if run.root_scope_id else "queued"
    run.message = "仓库解析准备继续"
    job = db.get(Job, run.job_id) if run.job_id else None
    if job:
        job.status = JobStatus.queued
        job.message = run.message
        job.error = None
    db.commit()
    db.refresh(run)
    launch_repository_analysis(run.id)
    return run
