from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import ActionRequest, ImplementationRun, Job, JobStatus, ProjectActionRun
from app.schemas import ActionRequestRead
from app.services.action_requests import (
    launch_action_request,
    publish_action_request,
    restore_target_after_failure,
    running_action_requests,
)

router = APIRouter(tags=["action-requests"])


@router.get("/action-requests/{action_id}", response_model=ActionRequestRead)
def read_action_request(
    action_id: str,
    db: Session = Depends(get_db),
) -> ActionRequest:
    action = db.get(ActionRequest, action_id)
    if not action:
        raise HTTPException(404, "未找到操作请求")
    return action


@router.get(
    "/projects/{project_id}/action-requests",
    response_model=list[ActionRequestRead],
)
def list_action_requests(
    project_id: str,
    db: Session = Depends(get_db),
) -> list[ActionRequest]:
    return list(
        db.scalars(
            select(ActionRequest)
            .where(ActionRequest.project_id == project_id)
            .order_by(ActionRequest.created_at.desc())
            .limit(200)
        ).all()
    )


@router.post(
    "/action-requests/{action_id}/retry",
    response_model=ActionRequestRead,
)
async def retry_action_request(
    action_id: str,
    db: Session = Depends(get_db),
) -> ActionRequest:
    action = db.get(ActionRequest, action_id)
    if not action:
        raise HTTPException(404, "未找到操作请求")
    if action.status not in {"failed", "interrupted"} or not action.retryable:
        raise HTTPException(409, "该操作当前无法重试")
    action.status = "queued"
    action.stage = "queued"
    action.progress = 0
    action.message = "操作已重新排队"
    action.error = None
    action.completed_at = None
    if action.action_type == "implementation_solution":
        run = db.get(ImplementationRun, action.target_id)
        if run:
            run.status = JobStatus.interrupted
            run.stage = "solution_planning"
            job = db.get(Job, run.job_id) if run.job_id else None
            if job:
                job.status = JobStatus.interrupted
                job.error = None
                job.message = "正在重试生成修复计划"
    elif action.action_type == "project_action_solution":
        run = db.get(ProjectActionRun, action.target_id)
        if run:
            run.status = JobStatus.interrupted
            run.stage = "solution_planning"
            job = db.get(Job, run.job_id) if run.job_id else None
            if job:
                job.status = JobStatus.interrupted
                job.error = None
                job.message = "正在重试生成项目修复计划"
    db.commit()
    await publish_action_request(action)
    launch_action_request(action.id)
    return action


@router.post(
    "/action-requests/{action_id}/cancel",
    response_model=ActionRequestRead,
)
async def cancel_action_request(
    action_id: str,
    db: Session = Depends(get_db),
) -> ActionRequest:
    action = db.get(ActionRequest, action_id)
    if not action:
        raise HTTPException(404, "未找到操作请求")
    if action.status not in {"queued", "running"}:
        raise HTTPException(409, "该操作当前无法取消")
    action.status = "cancelled"
    action.stage = "cancelled"
    action.message = "操作已取消"
    action.retryable = False
    task = running_action_requests.get(action.id)
    if task and not task.done():
        task.cancel()
    await restore_target_after_failure(
        db,
        action,
        {
            "code": "cancelled",
            "message": "用户取消了后台操作",
            "stage": action.stage,
            "retryable": True,
            "context": {},
        },
    )
    db.commit()
    await publish_action_request(action)
    return action
