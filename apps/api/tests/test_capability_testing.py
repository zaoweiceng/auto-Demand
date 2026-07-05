"""Tests for capability entity binding and external availability testing."""

import pytest
from sqlalchemy import select

from app.models import (
    CapabilityTest,
    CapabilityTestRun,
    DesignScope,
    DesignStatus,
    Project,
    SharedCapability,
)
from app.schemas import (
    CapabilityBindRequest,
    CapabilityTestCreate,
)
from app.services.capabilities import (
    bind_capability_to_scope,
    get_scope_capabilities,
    is_external_category,
    unbind_capability,
)
from app.services.capability_testing import (
    execute_capability_test,
    run_capability_tests,
    update_availability_from_test_run,
)
from app.services.interface_contracts import integration_readiness


import uuid


# ── Helpers ──


def _project(db) -> Project:
    uid = uuid.uuid4().hex[:8]
    project = Project(
        name="test-proj",
        slug=f"test-proj-{uid}",
        goal="test goal",
        path=f"/tmp/test-proj-{uid}",
        kind="new",
    )
    db.add(project)
    db.flush()
    return project


def _scope(db, project: Project, name: str = "test-scope") -> DesignScope:
    scope = DesignScope(
        project_id=project.id,
        name=name,
        depth=0,
        status=DesignStatus.approved,
        revision=1,
    )
    db.add(scope)
    db.flush()
    return scope


def _capability(
    db,
    project: Project,
    category: str = "function",
    name: str = "test_func",
    stable_key: str = "cap:function:abc",
) -> SharedCapability:
    cap = SharedCapability(
        project_id=project.id,
        stable_key=stable_key,
        category=category,
        name=name,
        summary=f"Test {name}",
        status="ready",
        instructions={"signature": "def test_func()", "call_instructions": "http://localhost/"},
    )
    db.add(cap)
    db.flush()
    return cap


# ── Binding Tests ──


class TestCapabilityBinding:
    def test_bind_capability_to_scope(self, db):
        project = _project(db)
        scope = _scope(db, project)
        cap = _capability(db, project)

        result = bind_capability_to_scope(db, cap.id, scope.id)
        assert result is not None
        assert result.bound_scope_id == scope.id
        assert result.provider == scope.name

    def test_bind_cross_project_raises(self, db):
        project_a = _project(db)
        scope_a = _scope(db, project_a, name="scope-a")
        uid = uuid.uuid4().hex[:8]
        project_b = Project(name="other", slug=f"other-{uid}", goal="other goal", path=f"/tmp/other-{uid}", kind="new")
        db.add(project_b)
        db.flush()
        cap_b = _capability(db, project_b, stable_key="cap:function:xyz")

        with pytest.raises(ValueError, match="同一项目"):
            bind_capability_to_scope(db, cap_b.id, scope_a.id)

    def test_unbind_capability(self, db):
        project = _project(db)
        scope = _scope(db, project)
        cap = _capability(db, project)
        bind_capability_to_scope(db, cap.id, scope.id)

        result = unbind_capability(db, cap.id)
        assert result.bound_scope_id is None

    def test_get_scope_capabilities(self, db):
        project = _project(db)
        scope = _scope(db, project)
        cap1 = _capability(db, project, stable_key="cap:function:aaa")
        cap2 = _capability(db, project, stable_key="cap:function:bbb")
        bind_capability_to_scope(db, cap1.id, scope.id)
        bind_capability_to_scope(db, cap2.id, scope.id)

        caps = get_scope_capabilities(db, scope.id)
        assert len(caps) == 2
        keys = {c.stable_key for c in caps}
        assert "cap:function:aaa" in keys
        assert "cap:function:bbb" in keys

    def test_bind_nonexistent_capability_raises(self, db):
        scope = _scope(db, _project(db))
        with pytest.raises(ValueError, match="共享能力不存在"):
            bind_capability_to_scope(db, "nonexistent", scope.id)

    def test_bind_nonexistent_scope_raises(self, db):
        project = _project(db)
        cap = _capability(db, project)
        with pytest.raises(ValueError, match="设计作用域不存在"):
            bind_capability_to_scope(db, cap.id, "nonexistent")


# ── External Category Detection ──


class TestExternalCategory:
    def test_internal_categories(self):
        assert not is_external_category("function")
        assert not is_external_category("interface")
        assert not is_external_category("api")
        assert not is_external_category("type")
        assert not is_external_category("variable")
        assert not is_external_category("other")

    def test_external_categories(self):
        assert is_external_category("external_api")
        assert is_external_category("external_grpc")
        assert is_external_category("external_graphql")
        assert is_external_category("external_websocket")
        assert is_external_category("external_webhook")
        assert is_external_category("external_message_queue")
        assert is_external_category("external_database")
        assert is_external_category("external_cache")
        assert is_external_category("external_object_storage")
        assert is_external_category("external_file_transfer")
        assert is_external_category("external_function")
        assert is_external_category("external_sdk")


# ── Availability Status Flow ──


class TestAvailabilityStatusFlow:
    def test_availability_defaults_to_unknown(self, db):
        project = _project(db)
        cap = _capability(db, project, category="external_api")
        assert cap.availability_status == "unknown"

    def test_update_availability_from_passed_test(self, db):
        project = _project(db)
        cap = _capability(db, project, category="external_api")
        test = CapabilityTest(
            capability_id=cap.id,
            test_type="custom",
            test_content="exit 0",
        )
        db.add(test)
        db.flush()

        run = CapabilityTestRun(
            test_id=test.id,
            capability_id=cap.id,
            status="passed",
            output="ok",
        )
        db.add(run)
        db.flush()

        update_availability_from_test_run(db, run)
        db.refresh(cap)
        assert cap.availability_status == "available"

    def test_update_availability_from_failed_test(self, db):
        project = _project(db)
        cap = _capability(db, project, category="external_api")
        test = CapabilityTest(
            capability_id=cap.id,
            test_type="custom",
            test_content="exit 1",
        )
        db.add(test)
        db.flush()

        run = CapabilityTestRun(
            test_id=test.id,
            capability_id=cap.id,
            status="failed",
            error="command failed",
        )
        db.add(run)
        db.flush()

        update_availability_from_test_run(db, run)
        db.refresh(cap)
        assert cap.availability_status == "unavailable"

    def test_internal_capability_not_affected_by_test(self, db):
        project = _project(db)
        cap = _capability(db, project, category="function")
        cap.availability_status = "available"
        db.flush()

        test = CapabilityTest(
            capability_id=cap.id,
            test_type="custom",
            test_content="exit 1",
        )
        db.add(test)
        db.flush()

        run = CapabilityTestRun(
            test_id=test.id,
            capability_id=cap.id,
            status="failed",
            error="failed",
        )
        db.add(run)
        db.flush()

        update_availability_from_test_run(db, run)
        db.refresh(cap)
        assert cap.availability_status == "available"


# ── Test Execution ──


class TestCapabilityTestExecution:
    def test_execute_custom_test_passing(self, db):
        project = _project(db)
        cap = _capability(db, project, category="external_api")
        test = CapabilityTest(
            capability_id=cap.id,
            test_type="custom",
            test_content="echo hello",
        )
        db.add(test)
        db.flush()

        import asyncio
        run = asyncio.run(execute_capability_test(db, test.id))
        assert run.status == "passed"
        assert "hello" in (run.output or "")

    def test_execute_custom_test_failing(self, db):
        project = _project(db)
        cap = _capability(db, project, category="external_api")
        test = CapabilityTest(
            capability_id=cap.id,
            test_type="custom",
            test_content="exit 1",
        )
        db.add(test)
        db.flush()

        import asyncio
        run = asyncio.run(execute_capability_test(db, test.id))
        assert run.status == "failed"

    def test_execute_custom_test_timeout(self, db):
        project = _project(db)
        cap = _capability(db, project, category="external_api")
        test = CapabilityTest(
            capability_id=cap.id,
            test_type="custom",
            test_content="sleep 10",
        )
        db.add(test)
        db.flush()

        import asyncio
        run = asyncio.run(execute_capability_test(db, test.id, timeout_seconds=1))
        assert run.status == "failed"
        assert "超时" in (run.error or "")

    def test_execute_nonexistent_test_raises(self, db):
        import asyncio
        with pytest.raises(ValueError, match="测试配置不存在"):
            asyncio.run(execute_capability_test(db, "nonexistent"))


# ── Non-Blocking Tests ──


class TestNonBlocking:
    def test_unavailable_capability_in_integration_warnings(self, db):
        project = _project(db)
        scope = _scope(db, project)
        scope.revision = 1
        scope.implemented_revision = 1
        scope.implementation_status = "up_to_date"
        cap = _capability(db, project, category="external_api", name="ext_api")
        cap.availability_status = "unavailable"
        db.flush()

        readiness = integration_readiness(db, project)
        assert readiness["ready"] is True
        assert len(readiness["blockers"]) == 0
        assert any("ext_api" in w for w in readiness["warnings"])

    def test_available_capability_not_in_warnings(self, db):
        project = _project(db)
        scope = _scope(db, project)
        scope.revision = 1
        scope.implemented_revision = 1
        scope.implementation_status = "up_to_date"
        cap = _capability(db, project, category="external_api", name="ext_api")
        cap.availability_status = "available"
        db.flush()

        readiness = integration_readiness(db, project)
        assert readiness["ready"] is True
        assert not any("ext_api" in w for w in readiness["warnings"])

    def test_availability_hint_for_unavailable(self, db):
        from app.services.implementation import _build_external_availability_hint

        project = _project(db)
        cap = _capability(db, project, category="external_api", name="ext_api")
        cap.availability_status = "unavailable"
        db.flush()

        hint = _build_external_availability_hint(db, project.id)
        assert "ext_api" in hint
        assert "不可用" in hint or "失败" in hint
        assert "不要" in hint or "非阻断" in hint

    def test_availability_hint_for_unknown(self, db):
        from app.services.implementation import _build_external_availability_hint

        project = _project(db)
        cap = _capability(db, project, category="external_api", name="ext_api")
        cap.availability_status = "unknown"
        db.flush()

        hint = _build_external_availability_hint(db, project.id)
        assert "ext_api" in hint
        assert "尚未" in hint

    def test_availability_hint_empty_when_all_available(self, db):
        from app.services.implementation import _build_external_availability_hint

        project = _project(db)
        cap = _capability(db, project, category="external_api", name="ext_api")
        cap.availability_status = "available"
        db.flush()

        hint = _build_external_availability_hint(db, project.id)
        assert hint == ""
