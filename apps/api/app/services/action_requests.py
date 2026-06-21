import asyncio
from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.events import event_bus
from app.models import ActionRequest
from app.schemas import ActionRequestRead

running_action_requests: dict[str, asyncio.Task] = {}


def serialize_action_request(action: ActionRequest) -> dict[str, Any]:
    return ActionRequestRead.model_validate(action).model_dump(mode="json")


async def publish_action_request(action: ActionRequest) -> None:
    await event_bus.publish(
        {
            "type": "action-request.updated",
            "project_id": action.project_id,
            "action_request": serialize_action_request(action),
        }
    )


def find_action_request(
    db: Session,
    *,
    project_id: str,
    action_type: str,
    target_type: str,
    target_id: str,
    idempotency_key: str,
) -> ActionRequest | None:
    return db.scalar(
        select(ActionRequest).where(
            ActionRequest.project_id == project_id,
            ActionRequest.action_type == action_type,
            ActionRequest.target_type == target_type,
            ActionRequest.target_id == target_id,
            ActionRequest.idempotency_key == idempotency_key,
        )
    )


def create_action_request(
    db: Session,
    *,
    project_id: str,
    action_type: str,
    target_type: str,
    target_id: str,
    idempotency_key: str,
    payload: dict[str, Any],
    job_id: str | None = None,
    message: str = "操作已受理，等待后台执行",
) -> tuple[ActionRequest, bool]:
    existing = find_action_request(
        db,
        project_id=project_id,
        action_type=action_type,
        target_type=target_type,
        target_id=target_id,
        idempotency_key=idempotency_key,
    )
    if existing:
        return existing, False
    action = ActionRequest(
        project_id=project_id,
        action_type=action_type,
        target_type=target_type,
        target_id=target_id,
        idempotency_key=idempotency_key,
        payload=payload,
        status="queued",
        stage="queued",
        progress=0,
        message=message,
        job_id=job_id,
        retryable=True,
        recovery_policy="replay",
    )
    db.add(action)
    db.flush()
    return action, True


def action_error(
    exc: Exception,
    *,
    stage: str,
) -> dict[str, Any]:
    if isinstance(exc, HTTPException):
        message = str(exc.detail)
        code = f"http_{exc.status_code}"
        retryable = exc.status_code not in {400, 404}
    else:
        message = str(exc) or type(exc).__name__
        code = type(exc).__name__
        retryable = True
    return {
        "code": code,
        "message": message,
        "stage": stage,
        "retryable": retryable,
        "context": {},
    }


async def execute_action_request(action_id: str) -> None:
    with SessionLocal() as db:
        action = db.get(ActionRequest, action_id)
        if not action or action.status not in {"queued", "interrupted"}:
            return
        action.status = "running"
        action.stage = "dispatching"
        action.progress = 5
        action.message = "后台操作正在启动"
        action.error = None
        db.commit()
        await publish_action_request(action)
        try:
            if action.action_type == "implementation_solution":
                from app.routers.implementations import apply_repair_solution
                from app.schemas import ImplementationSolutionSelection

                action.stage = "generating_solution_plan"
                action.progress = 20
                action.message = "正在根据所选方案生成修复计划"
                db.commit()
                await publish_action_request(action)
                task = await apply_repair_solution(
                    action.target_id,
                    ImplementationSolutionSelection.model_validate(action.payload),
                    db,
                )
                action.result = {
                    "implementation_id": task.run.id,
                    "stage": task.run.stage,
                    "status": task.run.status,
                }
            elif action.action_type == "project_action_solution":
                from app.routers.project_actions import apply_project_action_solution
                from app.schemas import ProjectActionSolutionSelection

                action.stage = "generating_solution_plan"
                action.progress = 20
                action.message = "正在生成项目级修复计划"
                db.commit()
                await publish_action_request(action)
                run = await apply_project_action_solution(
                    action.target_id,
                    ProjectActionSolutionSelection.model_validate(action.payload),
                    db,
                )
                action.result = {
                    "project_action_id": run.id,
                    "stage": run.stage,
                    "status": run.status,
                }
            elif action.action_type == "capability_extraction":
                from app.locale import ui_language_name
                from app.models import CapabilityCandidate, Project
                from app.schemas import CapabilityExtraction
                from app.services.design import active_provider
                from app.services.llm import OpenAICompatibleClient
                from app.services.prompts import (
                    CAPABILITY_EXTRACTION_PROMPT,
                    PRODUCT_DESIGNER,
                )

                project = db.get(Project, action.target_id)
                if not project:
                    raise RuntimeError("项目不存在")
                action.stage = "extracting_candidates"
                action.progress = 20
                action.message = "正在识别项目描述中的外部能力"
                db.commit()
                await publish_action_request(action)
                result = await OpenAICompatibleClient(active_provider(db)).complete_json(
                    system=PRODUCT_DESIGNER.format(language=ui_language_name()),
                    prompt=CAPABILITY_EXTRACTION_PROMPT.format(
                        project={
                            "name": project.name,
                            "goal": project.goal,
                            "description": project.description,
                        },
                        language=ui_language_name(),
                    ),
                    schema=CapabilityExtraction,
                )
                candidate_ids: list[str] = []
                for item in result.candidates:
                    candidate = CapabilityCandidate(
                        project_id=project.id,
                        action_request_id=action.id,
                        **item.model_dump(),
                    )
                    db.add(candidate)
                    db.flush()
                    candidate_ids.append(candidate.id)
                action.result = {"candidate_ids": candidate_ids}
            else:
                raise RuntimeError(f"不支持的持久化操作类型：{action.action_type}")
            action.status = "succeeded"
            action.stage = "completed"
            action.progress = 100
            action.message = "操作已完成并继续任务"
            action.error = None
            action.completed_at = datetime.now(UTC)
            db.commit()
            await publish_action_request(action)
        except asyncio.CancelledError:
            db.refresh(action)
            if action.status == "cancelled":
                return
            action.status = "interrupted"
            action.stage = "interrupted"
            action.message = "后台操作被中断，可重试"
            action.error = {
                "code": "cancelled",
                "message": action.message,
                "stage": action.stage,
                "retryable": True,
                "context": {},
            }
            db.commit()
            await publish_action_request(action)
            raise
        except Exception as exc:
            failure = action_error(exc, stage=action.stage)
            action.status = "failed"
            action.stage = "failed"
            action.progress = 100
            action.message = failure["message"]
            action.error = failure
            action.retryable = bool(failure["retryable"])
            action.completed_at = datetime.now(UTC)
            await restore_target_after_failure(db, action, failure)
            db.commit()
            await publish_action_request(action)


async def restore_target_after_failure(
    db: Session,
    action: ActionRequest,
    failure: dict[str, Any],
) -> None:
    if action.action_type == "implementation_solution":
        from app.models import ImplementationRun, Job, JobStatus
        from app.routers.implementations import publish_workbench_update

        run = db.get(ImplementationRun, action.target_id)
        if run:
            run.status = JobStatus.interrupted
            run.stage = "waiting_solution"
            previous = dict(run.last_failure or {})
            run.last_failure = previous | {"solution_generation_error": failure}
            job = db.get(Job, run.job_id) if run.job_id else None
            if job:
                job.status = JobStatus.interrupted
                job.error = failure["message"]
                job.message = "修复方案生成失败，请重新选择方案"
            await publish_workbench_update(run.project_id)
    elif action.action_type == "project_action_solution":
        from app.models import Job, JobStatus, ProjectActionRun
        from app.services.project_actions import publish_project_action

        run = db.get(ProjectActionRun, action.target_id)
        if run:
            run.status = JobStatus.interrupted
            run.stage = "waiting_solution"
            previous = dict(run.last_failure or {})
            run.last_failure = previous | {"solution_generation_error": failure}
            job = db.get(Job, run.job_id) if run.job_id else None
            if job:
                job.status = JobStatus.interrupted
                job.error = failure["message"]
                job.message = "项目修复方案生成失败，请重新选择"
                await publish_project_action(job, run.project_id)


def launch_action_request(action_id: str) -> None:
    task = running_action_requests.get(action_id)
    if task and not task.done():
        return
    task = asyncio.create_task(execute_action_request(action_id))
    running_action_requests[action_id] = task
    task.add_done_callback(lambda _: running_action_requests.pop(action_id, None))


def recover_action_requests() -> None:
    with SessionLocal() as db:
        actions = list(
            db.scalars(
                select(ActionRequest).where(ActionRequest.status.in_(["queued", "running"]))
            ).all()
        )
        for action in actions:
            if action.status == "running":
                action.status = "queued"
                action.stage = "queued"
                action.progress = 0
                action.message = "应用重启后恢复后台操作"
                action.error = None
        db.commit()
        ids = [action.id for action in actions]
    for action_id in ids:
        launch_action_request(action_id)
