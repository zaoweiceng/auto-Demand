from pathlib import Path
from uuid import uuid4

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import (
    ActionRequest,
    Job,
    JobStatus,
    Project,
    ProjectActionCommandApproval,
    ProjectActionRepairRound,
    ProjectActionRun,
)
from app.schemas import (
    ActionRequestRead,
    ImplementationCommandRevisionRequest,
    JobRead,
    ProjectActionApproveRequest,
    ProjectActionAutoReviewUpdate,
    ProjectActionCatalogItem,
    ProjectActionCommandApprovalRead,
    ProjectActionPreviewRequest,
    ProjectActionRead,
    ProjectActionRegenerateRequest,
    ProjectActionSolutionSelection,
)
from app.services.action_requests import (
    create_action_request,
    launch_action_request,
    publish_action_request,
)
from app.services.implementation import assess_command_risks
from app.services.interface_contracts import (
    integration_readiness,
    latest_interface_document,
    rebuild_interface_document,
)
from app.services.project_actions import (
    ACTION_CATALOG,
    base_project_action_instruction,
    generate_project_action_plan,
    launch_project_action,
    publish_project_action,
    source_fingerprint,
)
from app.services.project_contracts import ensure_project_contract
from app.services.workspace import git_status

router = APIRouter(tags=["project-actions"])


@router.get("/projects/{project_id}/contract")
def read_project_contract(project_id: str, db: Session = Depends(get_db)) -> dict:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "未找到项目")
    contract = ensure_project_contract(db, project)
    db.commit()
    return {
        "revision": contract.revision,
        "source_commit_sha": contract.source_commit_sha,
        "fingerprint": contract.fingerprint,
        "snapshot": contract.snapshot,
        "created_at": contract.created_at,
        "updated_at": contract.updated_at,
    }


def serialize_action(db: Session, run: ProjectActionRun) -> ProjectActionRead:
    approvals = list(
        db.scalars(
            select(ProjectActionCommandApproval)
            .where(ProjectActionCommandApproval.project_action_id == run.id)
            .order_by(ProjectActionCommandApproval.created_at)
        ).all()
    )
    payload = ProjectActionRead.model_validate(run)
    repair_rounds = list(
        db.scalars(
            select(ProjectActionRepairRound)
            .where(ProjectActionRepairRound.project_action_id == run.id)
            .order_by(ProjectActionRepairRound.round_number)
        ).all()
    )
    return payload.model_copy(
        update={
            "approvals": [
                ProjectActionCommandApprovalRead.model_validate(item) for item in approvals
            ],
            "repair_rounds": repair_rounds,
        }
    )


@router.get(
    "/projects/{project_id}/actions/catalog",
    response_model=list[ProjectActionCatalogItem],
)
def project_action_catalog(
    project_id: str, db: Session = Depends(get_db)
) -> list[ProjectActionCatalogItem]:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "未找到项目")
    root = Path(project.path)
    result: list[ProjectActionCatalogItem] = []
    for action_type, (title, description) in ACTION_CATALOG.items():
        latest = db.scalar(
            select(ProjectActionRun)
            .where(
                ProjectActionRun.project_id == project_id,
                ProjectActionRun.action_type == action_type,
            )
            .order_by(ProjectActionRun.created_at.desc())
        )
        exists = (
            (root / "README.md").is_file()
            if action_type == "readme"
            else (root / "doc").is_dir()
            if action_type in {"documentation", "health_check"}
            else git_status(root).get("dirty", False)
            if action_type == "git_workspace"
            else bool(latest and latest.status == JobStatus.completed)
        )
        readiness = (
            integration_readiness(db, project)
            if action_type == "integration_test"
            else {"ready": True, "blockers": [], "warnings": []}
        )
        result.append(
            ProjectActionCatalogItem(
                action_type=action_type,
                title=title,
                description=description,
                available=bool(readiness["ready"]),
                blockers=list(readiness.get("blockers", [])),
                readiness=readiness,
                button_label=(
                    "自定义任务"
                    if action_type == "custom"
                    else "清理/提交工作区"
                    if action_type == "git_workspace"
                    else f"{'更新' if exists else '生成'}{title}"
                ),
                requires_license=action_type == "license_security"
                and not (root / "LICENSE").exists(),
                targets_exist=exists,
                latest_run=serialize_action(db, latest) if latest else None,
            )
        )
    return result


@router.get("/projects/{project_id}/interface-contracts")
def read_interface_contracts(
    project_id: str,
    db: Session = Depends(get_db),
) -> dict:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "未找到项目")
    return latest_interface_document(db, project)


@router.post("/projects/{project_id}/interface-contracts/rebuild")
def rebuild_interface_contracts(
    project_id: str,
    db: Session = Depends(get_db),
) -> dict:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "未找到项目")
    document = rebuild_interface_document(db, project)
    db.commit()
    return document


@router.get(
    "/projects/{project_id}/project-actions",
    response_model=list[ProjectActionRead],
)
def list_project_actions(project_id: str, db: Session = Depends(get_db)) -> list[ProjectActionRead]:
    if not db.get(Project, project_id):
        raise HTTPException(404, "未找到项目")
    runs = list(
        db.scalars(
            select(ProjectActionRun)
            .where(ProjectActionRun.project_id == project_id)
            .order_by(ProjectActionRun.updated_at.desc())
            .limit(100)
        ).all()
    )
    return [serialize_action(db, run) for run in runs]


@router.get("/projects/{project_id}/execution-workbench")
def execution_workbench(project_id: str, db: Session = Depends(get_db)) -> list[dict]:
    if not db.get(Project, project_id):
        raise HTTPException(404, "未找到项目")
    from app.routers.implementations import (
        implementation_workbench,
    )

    implementation_tasks = implementation_workbench(project_id, db)
    project_tasks = list_project_actions(project_id, db)
    combined = [
        {
            "task_kind": "implementation",
            "updated_at": task.run.updated_at,
            "implementation": task.model_dump(mode="json"),
            "project_action": None,
        }
        for task in implementation_tasks
    ] + [
        {
            "task_kind": "project_action",
            "updated_at": task.updated_at,
            "implementation": None,
            "project_action": task.model_dump(mode="json"),
        }
        for task in project_tasks
    ]
    return sorted(combined, key=lambda item: item["updated_at"], reverse=True)


@router.post(
    "/projects/{project_id}/actions/preview",
    response_model=ProjectActionRead,
)
async def preview_project_action(
    project_id: str,
    payload: ProjectActionPreviewRequest,
    db: Session = Depends(get_db),
) -> ProjectActionRead:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "未找到项目")
    try:
        plan = await generate_project_action_plan(
            db,
            project,
            payload.action_type,
            payload.instruction,
            payload.license_type,
        )
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    run = ProjectActionRun(
        project_id=project.id,
        action_type=payload.action_type,
        instruction=(
            f"{payload.instruction}\n许可证类型：{payload.license_type}".strip()
            if payload.license_type
            else payload.instruction
        ),
        status=JobStatus.queued,
        stage="draft",
        plan=plan.model_dump(),
        source_fingerprint=source_fingerprint(project),
        impact_analysis=plan.impact_analysis,
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    # git_workspace 无需用户审批，直接启动执行
    if payload.action_type == "git_workspace":
        job = Job(
            project_id=project.id,
            kind="project_action",
            status=JobStatus.queued,
            message="Git 工作区清理任务已排队",
            result={"project_action_id": run.id},
        )
        db.add(job)
        db.flush()
        run.job_id = job.id
        run.stage = "queued"
        run.status = JobStatus.queued
        run.auto_command_review = True
        db.commit()
        db.refresh(run)
        await publish_project_action(job, run.project_id)
        launch_project_action(run.id)
    return serialize_action(db, run)


@router.get("/project-actions/{run_id}", response_model=ProjectActionRead)
def read_project_action(run_id: str, db: Session = Depends(get_db)) -> ProjectActionRead:
    run = db.get(ProjectActionRun, run_id)
    if not run:
        raise HTTPException(404, "未找到项目功能任务")
    return serialize_action(db, run)


@router.post(
    "/project-actions/{run_id}/regenerate",
    response_model=ProjectActionRead,
)
async def regenerate_project_action(
    run_id: str,
    payload: ProjectActionRegenerateRequest,
    db: Session = Depends(get_db),
) -> ProjectActionRead:
    run = db.get(ProjectActionRun, run_id)
    if not run or run.stage != "draft":
        raise HTTPException(409, "只有暂存计划可以重新生成")
    project = db.get(Project, run.project_id)
    if not project:
        raise HTTPException(404, "未找到项目")
    plan = await generate_project_action_plan(
        db,
        project,
        run.action_type,
        payload.instruction or run.instruction,
    )
    run.instruction = payload.instruction or run.instruction
    run.excluded_files = payload.excluded_files
    run.plan = plan.model_dump()
    run.impact_analysis = plan.impact_analysis
    run.source_fingerprint = source_fingerprint(project)
    db.commit()
    return serialize_action(db, run)


@router.post(
    "/project-actions/{run_id}/approve",
    response_model=ProjectActionRead,
)
async def approve_project_action(
    run_id: str,
    payload: ProjectActionApproveRequest,
    db: Session = Depends(get_db),
) -> ProjectActionRead:
    run = db.get(ProjectActionRun, run_id)
    if not run or run.stage != "draft":
        raise HTTPException(409, "该计划当前无法确认")
    job = Job(
        project_id=run.project_id,
        kind="project_action",
        status=JobStatus.queued,
        message="项目功能任务已排队",
        result={"project_action_id": run.id},
    )
    db.add(job)
    db.flush()
    run.job_id = job.id
    run.stage = "queued"
    run.status = JobStatus.queued
    run.excluded_files = payload.excluded_files
    run.auto_command_review = payload.auto_command_review
    db.commit()
    await publish_project_action(job, run.project_id)
    launch_project_action(run.id)
    return serialize_action(db, run)


@router.post(
    "/project-actions/{run_id}/retry",
    response_model=ProjectActionRead,
)
async def retry_project_action(run_id: str, db: Session = Depends(get_db)) -> ProjectActionRead:
    run = db.get(ProjectActionRun, run_id)
    if not run or run.status not in {JobStatus.failed, JobStatus.interrupted}:
        raise HTTPException(409, "只有失败或中断的项目任务可以重试")
    job = db.get(Job, run.job_id) if run.job_id else None
    if not job:
        raise HTTPException(404, "未找到项目任务 Job")
    run.status = JobStatus.queued
    run.stage = "queued"
    state = dict(run.repair_state or {})
    state.pop("blocker", None)
    state.pop("internal_error", None)
    run.repair_state = state
    job.status = JobStatus.queued
    job.error = None
    job.progress = 0
    job.message = "项目功能任务已重新排队"
    db.commit()
    await publish_project_action(job, run.project_id)
    launch_project_action(run.id)
    return serialize_action(db, run)


@router.patch(
    "/project-actions/{run_id}/auto-command-review",
    response_model=ProjectActionRead,
)
async def update_project_action_auto_review(
    run_id: str,
    payload: ProjectActionAutoReviewUpdate,
    db: Session = Depends(get_db),
) -> ProjectActionRead:
    run = db.get(ProjectActionRun, run_id)
    if not run:
        raise HTTPException(404, "未找到项目功能任务")
    run.auto_command_review = payload.enabled
    job = db.get(Job, run.job_id) if run.job_id else None
    if payload.enabled and run.stage == "waiting_approval":
        project = db.get(Project, run.project_id)
        pending = list(
            db.scalars(
                select(ProjectActionCommandApproval).where(
                    ProjectActionCommandApproval.project_action_id == run.id,
                    ProjectActionCommandApproval.status == "pending",
                )
            ).all()
        )
        if project:
            decisions = await assess_command_risks(db, project, [item.command for item in pending])
            by_command = {item.command: item for item in decisions}
            for approval in pending:
                decision = by_command.get(approval.command)
                if decision and decision.risk == "safe":
                    approval.status = "approved"
        remaining = db.scalar(
            select(ProjectActionCommandApproval.id).where(
                ProjectActionCommandApproval.project_action_id == run.id,
                ProjectActionCommandApproval.status == "pending",
            )
        )
        if not remaining and job:
            run.status = JobStatus.queued
            run.stage = "queued"
            job.status = JobStatus.queued
            job.error = None
            job.message = "项目命令已通过自动审核，任务重新排队"
    db.commit()
    if run.status == JobStatus.queued:
        launch_project_action(run.id)
    if job:
        await publish_project_action(job, run.project_id)
    return serialize_action(db, run)


@router.post(
    "/project-actions/{run_id}/select-solution",
    response_model=ActionRequestRead,
    status_code=status.HTTP_202_ACCEPTED,
)
async def select_project_action_solution(
    run_id: str,
    payload: ProjectActionSolutionSelection,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
) -> ActionRequest:
    run = db.get(ProjectActionRun, run_id)
    if not run:
        raise HTTPException(404, "未找到项目任务")
    active = db.scalar(
        select(ActionRequest)
        .where(
            ActionRequest.action_type == "project_action_solution",
            ActionRequest.target_id == run.id,
            ActionRequest.status.in_(["queued", "running"]),
        )
        .order_by(ActionRequest.created_at.desc())
    )
    if active:
        return active
    if run.stage != "waiting_solution":
        raise HTTPException(409, "该项目任务当前不需要选择方案")
    action, created = create_action_request(
        db,
        project_id=run.project_id,
        action_type="project_action_solution",
        target_type="project_action",
        target_id=run.id,
        idempotency_key=idempotency_key or str(uuid4()),
        payload=payload.model_dump(exclude_none=True),
        job_id=run.job_id,
        message="项目修复方案已受理，正在后台生成计划",
    )
    if created:
        run.status = JobStatus.interrupted
        run.stage = "solution_planning"
        job = db.get(Job, run.job_id) if run.job_id else None
        if job:
            job.status = JobStatus.interrupted
            job.progress = 60
            job.error = None
            job.message = "正在根据用户选择生成项目修复计划"
        db.commit()
        await publish_action_request(action)
        if job:
            await publish_project_action(job, run.project_id)
        launch_action_request(action.id)
    return action


async def apply_project_action_solution(
    run_id: str,
    payload: ProjectActionSolutionSelection,
    db: Session,
) -> ProjectActionRead:
    run = db.get(ProjectActionRun, run_id)
    if not run or run.stage not in {"waiting_solution", "solution_planning"}:
        raise HTTPException(409, "该项目任务当前不需要选择方案")
    project = db.get(Project, run.project_id)
    job = db.get(Job, run.job_id) if run.job_id else None
    if not project or not job:
        raise HTTPException(404, "未找到项目或任务 Job")
    if payload.option_id:
        option = next(
            (
                item
                for item in list(run.solution_options or [])
                if item.get("id") == payload.option_id
            ),
            None,
        )
        if not option:
            raise HTTPException(404, "未找到所选方案")
        solution = {"source": "model_option", **option}
        instruction = str(option.get("instruction") or option.get("description") or "")
    else:
        instruction = str(payload.custom_solution)
        solution = {
            "source": "custom",
            "title": "用户自定义项目方案",
            "description": instruction,
            "action": "directed_repair",
            "instruction": instruction,
        }
    state = dict(run.repair_state or {})
    base_instruction = base_project_action_instruction(
        str(state.get("base_instruction") or run.instruction)
    )
    state["base_instruction"] = base_instruction
    state["solution_count"] = int(state.get("solution_count") or 0) + 1
    state["latest_user_direction"] = instruction
    state.pop("blocker", None)
    state.pop("internal_error", None)
    revised_instruction = (
        f"{base_instruction}\n\n用户最新确认的修复方向：{instruction}\n"
        "请基于当前 HEAD、真实声明、调用点和完整验证结果生成最小修改；"
        "不要沿用此前失败方案中未经源码证实的新类型或接口。"
    )
    try:
        plan = await generate_project_action_plan(
            db,
            project,
            run.action_type,
            revised_instruction,
        )
    except Exception as exc:
        detail = str(exc) or repr(exc) or type(exc).__name__
        raise HTTPException(409, f"无法生成所选项目方案：{detail}") from exc
    run.instruction = revised_instruction
    run.plan = plan.model_dump()
    run.impact_analysis = plan.impact_analysis
    run.source_fingerprint = source_fingerprint(project)
    run.selected_solution = solution
    run.solution_options = []
    run.last_failure = None
    state["no_progress_count"] = min(
        int(state.get("no_progress_count") or 0),
        max(0, run.max_repairs - 1),
    )
    state["generation_failures"] = min(
        int(state.get("generation_failures") or 0),
        max(0, run.max_repairs - 1),
    )
    run.repair_state = state
    run.status = JobStatus.queued
    run.stage = "queued"
    job.status = JobStatus.queued
    job.progress = 0
    job.error = None
    job.message = "项目修复方案已生成，任务重新排队"
    db.commit()
    await publish_project_action(job, run.project_id)
    launch_project_action(run.id)
    return serialize_action(db, run)


@router.post(
    "/project-action-command-approvals/{approval_id}/approve",
    response_model=ProjectActionRead,
)
async def approve_project_action_command(
    approval_id: str, db: Session = Depends(get_db)
) -> ProjectActionRead:
    approval = db.get(ProjectActionCommandApproval, approval_id)
    if not approval or approval.status != "pending":
        raise HTTPException(409, "该命令当前无法批准")
    run = db.get(ProjectActionRun, approval.project_action_id)
    job = db.get(Job, run.job_id) if run and run.job_id else None
    if not run or not job:
        raise HTTPException(404, "未找到项目功能任务")
    approval.status = "approved"
    run.status = JobStatus.queued
    run.stage = "queued"
    job.status = JobStatus.queued
    job.message = "命令已批准，项目功能任务重新排队"
    db.commit()
    await publish_project_action(job, run.project_id)
    launch_project_action(run.id)
    return serialize_action(db, run)


@router.post(
    "/project-action-command-approvals/{approval_id}/reject",
    response_model=ProjectActionRead,
)
async def reject_project_action_command(
    approval_id: str, db: Session = Depends(get_db)
) -> ProjectActionRead:
    approval = db.get(ProjectActionCommandApproval, approval_id)
    if not approval or approval.status != "pending":
        raise HTTPException(409, "该命令当前无法拒绝")
    run = db.get(ProjectActionRun, approval.project_action_id)
    job = db.get(Job, run.job_id) if run and run.job_id else None
    if not run or not job:
        raise HTTPException(404, "未找到项目功能任务")
    approval.status = "rejected"
    run.status = JobStatus.failed
    run.stage = "failed"
    run.last_failure = {
        "exception_type": "CommandRejected",
        "failed_command": approval.command,
        "message": "用户拒绝执行项目任务命令",
    }
    job.status = JobStatus.failed
    job.message = "项目功能任务因命令被拒绝而停止"
    db.commit()
    await publish_project_action(job, run.project_id)
    return serialize_action(db, run)


@router.post(
    "/project-action-command-approvals/{approval_id}/revise",
    response_model=ProjectActionRead,
)
async def revise_project_action_command(
    approval_id: str,
    payload: ImplementationCommandRevisionRequest,
    db: Session = Depends(get_db),
) -> ProjectActionRead:
    approval = db.get(ProjectActionCommandApproval, approval_id)
    if not approval or approval.status != "pending":
        raise HTTPException(409, "该命令当前无法修改")
    run = db.get(ProjectActionRun, approval.project_action_id)
    project = db.get(Project, run.project_id) if run else None
    job = db.get(Job, run.job_id) if run and run.job_id else None
    if not run or not project or not job:
        raise HTTPException(404, "未找到项目功能任务")
    revised_instruction = (
        f"{run.instruction}\n\n原待审批命令：{approval.command}\n"
        f"用户修改意见：{payload.suggestion}\n"
        "请重新生成完整计划，使用满足意见的更安全命令或文件修复方案。"
    )
    plan = await generate_project_action_plan(db, project, run.action_type, revised_instruction)
    approval.status = "rejected"
    run.instruction = revised_instruction
    run.plan = plan.model_dump()
    run.impact_analysis = plan.impact_analysis
    run.status = JobStatus.queued
    run.stage = "queued"
    job.status = JobStatus.queued
    job.error = None
    job.message = "已按用户建议修改项目任务计划并重新排队"
    db.commit()
    await publish_project_action(job, run.project_id)
    launch_project_action(run.id)
    return serialize_action(db, run)


@router.post("/project-actions/{run_id}/dismiss", response_model=JobRead)
def dismiss_project_action(run_id: str, db: Session = Depends(get_db)) -> Job:
    """将项目功能任务从队列中移除。"""
    run = db.get(ProjectActionRun, run_id)
    if not run:
        raise HTTPException(404, "未找到项目功能任务")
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
        job.message = "项目功能任务已从队列移除"
    db.commit()
    return job or Job()
