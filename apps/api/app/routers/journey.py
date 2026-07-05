"""Journey / User Decisions / Execution Graph 端点。"""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import Project
from app.schemas import ExecutionGraph, ProjectJourney, UserDecision
from app.services.execution_graph import build_execution_graph
from app.services.journey import build_project_journey, start_project_journey
from app.services.user_decisions import build_user_decisions

router = APIRouter(tags=["journey"])


def _project_or_404(db: Session, project_id: str) -> Project:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "未找到项目")
    return project


@router.get("/projects/{project_id}/journey", response_model=ProjectJourney)
def read_journey(project_id: str, db: Session = Depends(get_db)) -> ProjectJourney:
    project = _project_or_404(db, project_id)
    return build_project_journey(db, project)


@router.post("/projects/{project_id}/journey/start", response_model=ProjectJourney)
async def start_journey(project_id: str, db: Session = Depends(get_db)) -> ProjectJourney:
    project = _project_or_404(db, project_id)
    await start_project_journey(project.id)
    db.expire_all()
    project = _project_or_404(db, project_id)
    return build_project_journey(db, project)


@router.post("/projects/{project_id}/journey/advance", response_model=ProjectJourney)
async def advance_journey(project_id: str, db: Session = Depends(get_db)) -> ProjectJourney:
    project = _project_or_404(db, project_id)
    await start_project_journey(project.id)
    db.expire_all()
    project = _project_or_404(db, project_id)
    return build_project_journey(db, project)


@router.get("/projects/{project_id}/user-decisions", response_model=list[UserDecision])
def read_user_decisions(
    project_id: str, db: Session = Depends(get_db)
) -> list[UserDecision]:
    project = _project_or_404(db, project_id)
    return build_user_decisions(db, project)


@router.get("/projects/{project_id}/execution-graph", response_model=ExecutionGraph)
def read_execution_graph(
    project_id: str, db: Session = Depends(get_db)
) -> ExecutionGraph:
    project = _project_or_404(db, project_id)
    return build_execution_graph(db, project)
