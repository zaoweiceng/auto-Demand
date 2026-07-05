"""Capability test and binding endpoints."""

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import (
    CapabilityTest,
    CapabilityTestRun,
    DesignScope,
    Job,
    JobStatus,
    Project,
    SharedCapability,
)
from app.schemas import (
    CapabilityBindRequest,
    CapabilityTestCreate,
    CapabilityTestRead,
    CapabilityTestRunRead,
    SharedCapabilityRead,
)
from app.services.capabilities import (
    bind_capability_to_scope,
    get_scope_capabilities,
    is_external_category,
    unbind_capability,
)
from app.services.capability_testing import (
    execute_capability_test,
    run_all_external_tests,
    run_capability_tests,
)

router = APIRouter(tags=["capability_tests"])


def _resolve_capability(db: Session, project_id: str, stable_key: str) -> SharedCapability:
    capability = db.scalar(
        select(SharedCapability).where(
            SharedCapability.project_id == project_id,
            SharedCapability.stable_key == stable_key,
        )
    )
    if not capability:
        raise HTTPException(404, "共享能力不存在")
    return capability


# ── Binding ──


@router.post(
    "/projects/{project_id}/capabilities/{stable_key}/bind",
    response_model=SharedCapabilityRead,
)
def bind(
    project_id: str,
    stable_key: str,
    body: CapabilityBindRequest,
    db: Session = Depends(get_db),
) -> SharedCapabilityRead:
    capability = _resolve_capability(db, project_id, stable_key)
    scope = db.get(DesignScope, body.scope_id)
    if not scope:
        raise HTTPException(404, "设计作用域不存在")
    if scope.project_id != project_id:
        raise HTTPException(400, "作用域与项目不匹配")
    bind_capability_to_scope(db, capability.id, scope.id)
    db.commit()
    return SharedCapabilityRead.model_validate(capability)


@router.post(
    "/projects/{project_id}/capabilities/{stable_key}/unbind",
    response_model=SharedCapabilityRead,
)
def unbind(
    project_id: str,
    stable_key: str,
    db: Session = Depends(get_db),
) -> SharedCapabilityRead:
    capability = _resolve_capability(db, project_id, stable_key)
    unbind_capability(db, capability.id)
    db.commit()
    return SharedCapabilityRead.model_validate(capability)


@router.get(
    "/projects/{project_id}/scopes/{scope_id}/capabilities",
    response_model=list[SharedCapabilityRead],
)
def list_scope_capabilities(
    project_id: str,
    scope_id: str,
    db: Session = Depends(get_db),
) -> list[SharedCapabilityRead]:
    scope = db.get(DesignScope, scope_id)
    if not scope or scope.project_id != project_id:
        raise HTTPException(404, "设计作用域不存在")
    capabilities = get_scope_capabilities(db, scope_id)
    return [SharedCapabilityRead.model_validate(c) for c in capabilities]


# ── Tests CRUD ──


@router.get(
    "/projects/{project_id}/capabilities/{stable_key}/tests",
    response_model=list[CapabilityTestRead],
)
def list_tests(
    project_id: str,
    stable_key: str,
    db: Session = Depends(get_db),
) -> list[CapabilityTestRead]:
    capability = _resolve_capability(db, project_id, stable_key)
    tests = db.scalars(
        select(CapabilityTest).where(CapabilityTest.capability_id == capability.id)
    ).all()
    return [CapabilityTestRead.model_validate(t) for t in tests]


@router.post(
    "/projects/{project_id}/capabilities/{stable_key}/tests",
    response_model=CapabilityTestRead,
    status_code=201,
)
def create_test(
    project_id: str,
    stable_key: str,
    body: CapabilityTestCreate,
    db: Session = Depends(get_db),
) -> CapabilityTestRead:
    capability = _resolve_capability(db, project_id, stable_key)
    if not is_external_category(capability.category):
        raise HTTPException(400, "仅外部能力可添加测试")
    test = CapabilityTest(
        capability_id=capability.id,
        test_type=body.test_type,
        test_content=body.test_content,
        description=body.description,
    )
    db.add(test)
    db.commit()
    db.refresh(test)
    return CapabilityTestRead.model_validate(test)


@router.delete(
    "/projects/{project_id}/capabilities/{stable_key}/tests/{test_id}",
    status_code=204,
)
def delete_test(
    project_id: str,
    stable_key: str,
    test_id: str,
    db: Session = Depends(get_db),
) -> None:
    _resolve_capability(db, project_id, stable_key)
    test = db.get(CapabilityTest, test_id)
    if not test:
        raise HTTPException(404, "测试配置不存在")
    db.delete(test)
    db.commit()


# ── Test Execution ──


@router.post(
    "/projects/{project_id}/capabilities/{stable_key}/test-run",
    response_model=CapabilityTestRunRead,
)
async def run_test(
    project_id: str,
    stable_key: str,
    db: Session = Depends(get_db),
) -> CapabilityTestRunRead:
    capability = _resolve_capability(db, project_id, stable_key)
    runs = await run_capability_tests(db, capability.id)
    if not runs:
        raise HTTPException(400, "该能力没有配置测试")
    db.commit()
    return CapabilityTestRunRead.model_validate(runs[0])


@router.post(
    "/projects/{project_id}/external-capabilities/test-all",
    response_model=list[CapabilityTestRunRead],
)
async def test_all_external(
    project_id: str,
    db: Session = Depends(get_db),
) -> list[CapabilityTestRunRead]:
    project = db.get(Project, project_id)
    if not project:
        raise HTTPException(404, "项目不存在")
    runs = await run_all_external_tests(db, project_id)
    db.commit()
    return [CapabilityTestRunRead.model_validate(r) for r in runs]


@router.get(
    "/projects/{project_id}/capabilities/{stable_key}/test-runs",
    response_model=list[CapabilityTestRunRead],
)
def list_test_runs(
    project_id: str,
    stable_key: str,
    db: Session = Depends(get_db),
) -> list[CapabilityTestRunRead]:
    capability = _resolve_capability(db, project_id, stable_key)
    runs = db.scalars(
        select(CapabilityTestRun)
        .where(CapabilityTestRun.capability_id == capability.id)
        .order_by(CapabilityTestRun.created_at.desc())
    ).all()
    return [CapabilityTestRunRead.model_validate(r) for r in runs]
