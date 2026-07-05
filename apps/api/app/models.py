import uuid
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def new_id() -> str:
    return str(uuid.uuid4())


def utcnow() -> datetime:
    return datetime.now(UTC)


class DesignStatus(StrEnum):
    draft = "draft"
    awaiting_approval = "awaiting_approval"
    approved = "approved"
    stale = "stale"
    implementing = "implementing"
    implemented = "implemented"
    failed = "failed"


class JobStatus(StrEnum):
    queued = "queued"
    running = "running"
    completed = "completed"
    failed = "failed"
    cancelled = "cancelled"
    interrupted = "interrupted"


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, onupdate=utcnow
    )


class ProviderConfig(TimestampMixin, Base):
    __tablename__ = "provider_configs"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(100), default="OpenAI Compatible")
    base_url: Mapped[str] = mapped_column(String(500), default="https://api.openai.com/v1")
    model_name: Mapped[str] = mapped_column(String(200))
    secret_ref: Mapped[str | None] = mapped_column(String(200))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    last_error: Mapped[str | None] = mapped_column(Text)
    context_window_tokens: Mapped[int] = mapped_column(Integer, default=128000)
    output_reserve_tokens: Mapped[int] = mapped_column(Integer, default=8000)


class AppSetting(TimestampMixin, Base):
    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[Any] = mapped_column(JSON)


class Project(TimestampMixin, Base):
    __tablename__ = "projects"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    name: Mapped[str] = mapped_column(String(200))
    slug: Mapped[str] = mapped_column(String(200), unique=True)
    goal: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text, default="")
    path: Mapped[str] = mapped_column(String(1000))
    kind: Mapped[str] = mapped_column(String(30), default="new")
    share_repository_context: Mapped[bool] = mapped_column(Boolean, default=False)
    git_branch: Mapped[str | None] = mapped_column(String(300))
    scan_summary: Mapped[Any | None] = mapped_column(JSON)
    dependency_baseline: Mapped[Any] = mapped_column(JSON, default=dict)
    current_change_set_id: Mapped[str | None] = mapped_column(
        ForeignKey("project_change_sets.id", ondelete="SET NULL", use_alter=True),
    )

    scopes: Mapped[list["DesignScope"]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )


class TechnologyRoute(TimestampMixin, Base):
    __tablename__ = "technology_routes"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    revision: Mapped[int] = mapped_column(Integer, default=1)
    status: Mapped[str] = mapped_column(String(30), default="draft")
    content: Mapped[Any] = mapped_column(JSON, default=dict)


class SharedCapability(TimestampMixin, Base):
    __tablename__ = "shared_capabilities"
    __table_args__ = (
        UniqueConstraint(
            "project_id",
            "stable_key",
            name="uq_shared_capability_key",
        ),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    stable_key: Mapped[str] = mapped_column(String(300))
    category: Mapped[str] = mapped_column(String(50))
    name: Mapped[str] = mapped_column(String(250))
    summary: Mapped[str] = mapped_column(Text, default="")
    provider: Mapped[str] = mapped_column(String(250), default="")
    source: Mapped[str] = mapped_column(String(50), default="manual")
    status: Mapped[str] = mapped_column(String(30), default="ready")
    implementation_status: Mapped[str] = mapped_column(String(30), default="planned")
    availability_status: Mapped[str] = mapped_column(String(30), default="unknown")
    bound_scope_id: Mapped[str | None] = mapped_column(
        ForeignKey("design_scopes.id", ondelete="SET NULL"), nullable=True
    )
    instructions: Mapped[Any] = mapped_column(JSON, default=dict)


class SharedCapabilityRevision(TimestampMixin, Base):
    __tablename__ = "shared_capability_revisions"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    capability_id: Mapped[str | None] = mapped_column(
        ForeignKey("shared_capabilities.id", ondelete="SET NULL")
    )
    project_action_id: Mapped[str | None] = mapped_column(
        ForeignKey(
            "project_action_runs.id",
            ondelete="SET NULL",
            use_alter=True,
        ),
    )
    action: Mapped[str] = mapped_column(String(20))
    before: Mapped[Any | None] = mapped_column(JSON)
    after: Mapped[Any | None] = mapped_column(JSON)
    commit_sha: Mapped[str | None] = mapped_column(String(100))


class CapabilityCandidate(TimestampMixin, Base):
    __tablename__ = "capability_candidates"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    action_request_id: Mapped[str | None] = mapped_column(
        ForeignKey("action_requests.id", ondelete="SET NULL", use_alter=True),
    )
    category: Mapped[str] = mapped_column(String(50))
    name: Mapped[str] = mapped_column(String(250))
    summary: Mapped[str] = mapped_column(Text, default="")
    provider: Mapped[str] = mapped_column(String(250), default="")
    instructions: Mapped[Any] = mapped_column(JSON, default=dict)
    rationale: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(30), default="pending")


class ProjectBriefRevision(TimestampMixin, Base):
    __tablename__ = "project_brief_revisions"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    revision: Mapped[int] = mapped_column(Integer)
    content: Mapped[Any] = mapped_column(JSON)


class ProjectPlanRevision(TimestampMixin, Base):
    __tablename__ = "project_plan_revisions"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    revision: Mapped[int] = mapped_column(Integer)
    content: Mapped[Any] = mapped_column(JSON)


class DesignScope(TimestampMixin, Base):
    __tablename__ = "design_scopes"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    parent_scope_id: Mapped[str | None] = mapped_column(
        ForeignKey("design_scopes.id", ondelete="CASCADE")
    )
    source_node_id: Mapped[str | None] = mapped_column(String)
    name: Mapped[str] = mapped_column(String(250))
    depth: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[DesignStatus] = mapped_column(Enum(DesignStatus), default=DesignStatus.draft)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    viewport: Mapped[Any | None] = mapped_column(JSON)
    implementation_status: Mapped[str] = mapped_column(String(30), default="not_started")
    implemented_revision: Mapped[int | None] = mapped_column(Integer)

    project: Mapped[Project] = relationship(back_populates="scopes")
    nodes: Mapped[list["DesignNode"]] = relationship(
        back_populates="scope", cascade="all, delete-orphan"
    )
    edges: Mapped[list["DesignEdge"]] = relationship(
        back_populates="scope", cascade="all, delete-orphan"
    )


class DesignNode(TimestampMixin, Base):
    __tablename__ = "design_nodes"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    scope_id: Mapped[str] = mapped_column(ForeignKey("design_scopes.id", ondelete="CASCADE"))
    node_key: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(50))
    label: Mapped[str] = mapped_column(String(250))
    description: Mapped[str] = mapped_column(Text, default="")
    details: Mapped[Any] = mapped_column(JSON, default=dict)
    position: Mapped[Any] = mapped_column(JSON, default=dict)
    parent_node_id: Mapped[str | None] = mapped_column(String)
    has_children: Mapped[bool] = mapped_column(Boolean, default=False)

    scope: Mapped[DesignScope] = relationship(back_populates="nodes")


class DesignEdge(TimestampMixin, Base):
    __tablename__ = "design_edges"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    scope_id: Mapped[str] = mapped_column(ForeignKey("design_scopes.id", ondelete="CASCADE"))
    source_node_key: Mapped[str] = mapped_column(String(200))
    target_node_key: Mapped[str] = mapped_column(String(200))
    label: Mapped[str] = mapped_column(String(250), default="")
    kind: Mapped[str] = mapped_column(String(50), default="dependency")

    scope: Mapped[DesignScope] = relationship(back_populates="edges")


class DesignRevision(TimestampMixin, Base):
    __tablename__ = "design_revisions"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    scope_id: Mapped[str] = mapped_column(ForeignKey("design_scopes.id", ondelete="CASCADE"))
    revision: Mapped[int] = mapped_column(Integer)
    reason: Mapped[str] = mapped_column(String(500), default="")
    snapshot: Mapped[Any] = mapped_column(JSON)
    change_set_id: Mapped[str | None] = mapped_column(
        ForeignKey("project_change_sets.id", ondelete="SET NULL")
    )


class ProjectChangeSet(TimestampMixin, Base):
    __tablename__ = "project_change_sets"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    parent_id: Mapped[str | None] = mapped_column(
        ForeignKey("project_change_sets.id", ondelete="SET NULL")
    )
    source: Mapped[str] = mapped_column(String(40), default="manual")
    instruction: Mapped[str] = mapped_column(Text, default="")
    summary: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(30), default="draft")
    impact_analysis: Mapped[Any] = mapped_column(JSON, default=dict)
    design_snapshot: Mapped[Any] = mapped_column(JSON, default=dict)
    implementation_plan: Mapped[Any | None] = mapped_column(JSON)
    implementation_plan_revision: Mapped[int] = mapped_column(Integer, default=0)
    current_plan_revision_id: Mapped[str | None] = mapped_column(
        ForeignKey(
            "change_set_plan_revisions.id",
            ondelete="SET NULL",
            use_alter=True,
        )
    )


class ChangeSetPlanRevision(TimestampMixin, Base):
    __tablename__ = "change_set_plan_revisions"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    change_set_id: Mapped[str] = mapped_column(
        ForeignKey("project_change_sets.id", ondelete="CASCADE")
    )
    parent_id: Mapped[str | None] = mapped_column(
        ForeignKey("change_set_plan_revisions.id", ondelete="SET NULL")
    )
    revision: Mapped[int] = mapped_column(Integer)
    instruction: Mapped[str] = mapped_column(Text, default="")
    plan: Mapped[Any] = mapped_column(JSON, default=dict)


class Approval(TimestampMixin, Base):
    __tablename__ = "approvals"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    scope_id: Mapped[str] = mapped_column(ForeignKey("design_scopes.id", ondelete="CASCADE"))
    revision: Mapped[int] = mapped_column(Integer)
    note: Mapped[str] = mapped_column(Text, default="")
    approved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Job(TimestampMixin, Base):
    __tablename__ = "jobs"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    project_id: Mapped[str | None] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(80))
    status: Mapped[JobStatus] = mapped_column(Enum(JobStatus), default=JobStatus.queued)
    progress: Mapped[int] = mapped_column(Integer, default=0)
    message: Mapped[str] = mapped_column(Text, default="")
    result: Mapped[Any | None] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(Text)


class ActionRequest(TimestampMixin, Base):
    __tablename__ = "action_requests"
    __table_args__ = (
        UniqueConstraint(
            "project_id",
            "action_type",
            "target_type",
            "target_id",
            "idempotency_key",
            name="uq_action_request_idempotency",
        ),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    action_type: Mapped[str] = mapped_column(String(100))
    target_type: Mapped[str] = mapped_column(String(80))
    target_id: Mapped[str] = mapped_column(String)
    idempotency_key: Mapped[str] = mapped_column(String(200))
    payload: Mapped[Any] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(30), default="queued")
    stage: Mapped[str] = mapped_column(String(80), default="queued")
    progress: Mapped[int] = mapped_column(Integer, default=0)
    message: Mapped[str] = mapped_column(Text, default="")
    result: Mapped[Any | None] = mapped_column(JSON)
    error: Mapped[Any | None] = mapped_column(JSON)
    job_id: Mapped[str | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"))
    retryable: Mapped[bool] = mapped_column(Boolean, default=True)
    recovery_policy: Mapped[str] = mapped_column(String(40), default="replay")
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ImplementationRun(TimestampMixin, Base):
    __tablename__ = "implementation_runs"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    scope_id: Mapped[str] = mapped_column(ForeignKey("design_scopes.id", ondelete="CASCADE"))
    job_id: Mapped[str | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"))
    status: Mapped[JobStatus] = mapped_column(Enum(JobStatus), default=JobStatus.queued)
    priority: Mapped[int] = mapped_column(Integer, default=0)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    plan: Mapped[Any] = mapped_column(JSON)
    summary: Mapped[str] = mapped_column(Text, default="")
    stage: Mapped[str] = mapped_column(String(40), default="queued")
    repair_attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_repairs: Mapped[int] = mapped_column(Integer, default=8)
    cumulative_repairs: Mapped[Any] = mapped_column(JSON, default=list)
    last_failure: Mapped[Any | None] = mapped_column(JSON)
    solution_options: Mapped[Any] = mapped_column(JSON, default=list)
    selected_solution: Mapped[Any | None] = mapped_column(JSON)
    batch_id: Mapped[str | None] = mapped_column(
        ForeignKey("implementation_batches.id", ondelete="SET NULL")
    )
    design_revision: Mapped[int] = mapped_column(Integer, default=1)
    base_commit_sha: Mapped[str | None] = mapped_column(String(100))
    plan_type: Mapped[str] = mapped_column(String(30), default="full")
    auto_command_review: Mapped[bool] = mapped_column(Boolean, default=False)
    planned_commit_sha: Mapped[str | None] = mapped_column(String(100))
    contract_fingerprint: Mapped[str] = mapped_column(String(100), default="")
    plan_fingerprint: Mapped[str] = mapped_column(String(100), default="")
    contract_repair_attempts: Mapped[int] = mapped_column(Integer, default=0)


class ImplementationBatch(TimestampMixin, Base):
    __tablename__ = "implementation_batches"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    root_scope_id: Mapped[str] = mapped_column(ForeignKey("design_scopes.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(String(40), default="draft")
    design_snapshot: Mapped[Any] = mapped_column(JSON, default=dict)
    impact_analysis: Mapped[Any] = mapped_column(JSON, default=dict)
    contract_fingerprint: Mapped[str] = mapped_column(String(100), default="")
    change_set_id: Mapped[str | None] = mapped_column(
        ForeignKey("project_change_sets.id", ondelete="SET NULL")
    )


class ImplementationDependency(TimestampMixin, Base):
    __tablename__ = "implementation_dependencies"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    batch_id: Mapped[str] = mapped_column(
        ForeignKey("implementation_batches.id", ondelete="CASCADE")
    )
    implementation_id: Mapped[str] = mapped_column(
        ForeignKey("implementation_runs.id", ondelete="CASCADE")
    )
    depends_on_id: Mapped[str] = mapped_column(
        ForeignKey("implementation_runs.id", ondelete="CASCADE")
    )


class ProjectInitializationRun(TimestampMixin, Base):
    __tablename__ = "project_initialization_runs"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    root_scope_id: Mapped[str | None] = mapped_column(
        ForeignKey("design_scopes.id", ondelete="SET NULL")
    )
    job_id: Mapped[str | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"))
    status: Mapped[JobStatus] = mapped_column(Enum(JobStatus), default=JobStatus.queued)
    design_fingerprint: Mapped[str] = mapped_column(String(100), default="")
    plan: Mapped[Any] = mapped_column(JSON, default=dict)
    files: Mapped[Any] = mapped_column(JSON, default=list)
    branch: Mapped[str | None] = mapped_column(String(300))
    commit_sha: Mapped[str | None] = mapped_column(String(100))


class ProjectActionRun(TimestampMixin, Base):
    __tablename__ = "project_action_runs"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    job_id: Mapped[str | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"))
    action_type: Mapped[str] = mapped_column(String(80))
    instruction: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[JobStatus] = mapped_column(Enum(JobStatus), default=JobStatus.queued)
    stage: Mapped[str] = mapped_column(String(40), default="draft")
    plan: Mapped[Any] = mapped_column(JSON, default=dict)
    excluded_files: Mapped[Any] = mapped_column(JSON, default=list)
    source_fingerprint: Mapped[str] = mapped_column(String(100), default="")
    impact_analysis: Mapped[Any] = mapped_column(JSON, default=dict)
    branch: Mapped[str | None] = mapped_column(String(300))
    commit_sha: Mapped[str | None] = mapped_column(String(100))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    repair_attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_repairs: Mapped[int] = mapped_column(Integer, default=8)
    last_failure: Mapped[Any | None] = mapped_column(JSON)
    repair_state: Mapped[Any] = mapped_column(JSON, default=dict)
    repair_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    auto_command_review: Mapped[bool] = mapped_column(Boolean, default=False)
    solution_options: Mapped[Any] = mapped_column(JSON, default=list)
    selected_solution: Mapped[Any | None] = mapped_column(JSON)


class ProjectActionRepairRound(TimestampMixin, Base):
    __tablename__ = "project_action_repair_rounds"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    project_action_id: Mapped[str] = mapped_column(
        ForeignKey("project_action_runs.id", ondelete="CASCADE")
    )
    round_number: Mapped[int] = mapped_column(Integer)
    diagnosis: Mapped[Any] = mapped_column(JSON, default=dict)
    strategy: Mapped[str] = mapped_column(String(80), default="")
    evidence: Mapped[Any] = mapped_column(JSON, default=dict)
    failure_signature: Mapped[str] = mapped_column(String(100), default="")
    patch_fingerprint: Mapped[str] = mapped_column(String(100), default="")
    plan: Mapped[Any] = mapped_column(JSON, default=dict)
    validation_result: Mapped[Any | None] = mapped_column(JSON)
    progress: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(40), default="generated")


class ProjectActionCommandRun(TimestampMixin, Base):
    __tablename__ = "project_action_command_runs"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    project_action_id: Mapped[str] = mapped_column(
        ForeignKey("project_action_runs.id", ondelete="CASCADE")
    )
    command: Mapped[str] = mapped_column(Text)
    exit_code: Mapped[int | None] = mapped_column(Integer)
    output: Mapped[str] = mapped_column(Text, default="")


class ProjectActionCommandApproval(TimestampMixin, Base):
    __tablename__ = "project_action_command_approvals"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    project_action_id: Mapped[str] = mapped_column(
        ForeignKey("project_action_runs.id", ondelete="CASCADE")
    )
    command: Mapped[str] = mapped_column(Text)
    command_hash: Mapped[str] = mapped_column(String(100))
    reason: Mapped[str] = mapped_column(Text, default="")
    impact: Mapped[str] = mapped_column(Text, default="")
    risk: Mapped[str] = mapped_column(String(40), default="approval_required")
    status: Mapped[str] = mapped_column(String(40), default="pending")
    execution_output: Mapped[str] = mapped_column(Text, default="")
    exit_code: Mapped[int | None] = mapped_column(Integer)
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DesignExpansionRun(TimestampMixin, Base):
    __tablename__ = "design_expansion_runs"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    root_scope_id: Mapped[str] = mapped_column(ForeignKey("design_scopes.id", ondelete="CASCADE"))
    job_id: Mapped[str | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"))
    status: Mapped[JobStatus] = mapped_column(Enum(JobStatus), default=JobStatus.queued)
    max_depth: Mapped[int] = mapped_column(Integer, default=32)
    node_limit: Mapped[int] = mapped_column(Integer, default=1000)
    auto_approve_descendants: Mapped[bool] = mapped_column(Boolean, default=False)
    processed_nodes: Mapped[int] = mapped_column(Integer, default=0)
    generated_scopes: Mapped[int] = mapped_column(Integer, default=0)
    failed_branches: Mapped[Any] = mapped_column(JSON, default=list)


class RepositoryAnalysisRun(TimestampMixin, Base):
    __tablename__ = "repository_analysis_runs"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    root_scope_id: Mapped[str | None] = mapped_column(
        ForeignKey("design_scopes.id", ondelete="SET NULL")
    )
    job_id: Mapped[str | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(40), default="queued")
    progress: Mapped[int] = mapped_column(Integer, default=0)
    message: Mapped[str] = mapped_column(Text, default="")
    total_files: Mapped[int] = mapped_column(Integer, default=0)
    processed_files: Mapped[int] = mapped_column(Integer, default=0)
    discovered_nodes: Mapped[int] = mapped_column(Integer, default=0)
    source_fingerprint: Mapped[str] = mapped_column(String(100), default="")
    evidence_snapshot: Mapped[Any] = mapped_column(JSON, default=dict)
    failed_branches: Mapped[Any] = mapped_column(JSON, default=list)


class StartupConfig(TimestampMixin, Base):
    __tablename__ = "startup_configs"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(200))
    command: Mapped[str] = mapped_column(Text)
    working_directory: Mapped[str] = mapped_column(String(500), default=".")
    service_type: Mapped[str] = mapped_column(String(50), default="service")
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    detected: Mapped[bool] = mapped_column(Boolean, default=False)


class RuntimeSession(TimestampMixin, Base):
    __tablename__ = "runtime_sessions"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    config_id: Mapped[str] = mapped_column(ForeignKey("startup_configs.id", ondelete="CASCADE"))
    status: Mapped[JobStatus] = mapped_column(Enum(JobStatus), default=JobStatus.queued)
    pid: Mapped[int | None] = mapped_column(Integer)
    exit_code: Mapped[int | None] = mapped_column(Integer)
    log_text: Mapped[str] = mapped_column(Text, default="")


class CommandRun(TimestampMixin, Base):
    __tablename__ = "command_runs"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    implementation_id: Mapped[str] = mapped_column(
        ForeignKey("implementation_runs.id", ondelete="CASCADE")
    )
    command: Mapped[str] = mapped_column(Text)
    exit_code: Mapped[int | None] = mapped_column(Integer)
    output: Mapped[str] = mapped_column(Text, default="")


class ImplementationRepairRound(TimestampMixin, Base):
    __tablename__ = "implementation_repair_rounds"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    implementation_id: Mapped[str] = mapped_column(
        ForeignKey("implementation_runs.id", ondelete="CASCADE")
    )
    round_number: Mapped[int] = mapped_column(Integer)
    diagnosis: Mapped[str] = mapped_column(Text, default="")
    plan: Mapped[Any] = mapped_column(JSON, default=dict)
    failure: Mapped[Any] = mapped_column(JSON, default=dict)
    status: Mapped[str] = mapped_column(String(40), default="generated")


class ImplementationCommandApproval(TimestampMixin, Base):
    __tablename__ = "implementation_command_approvals"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    implementation_id: Mapped[str] = mapped_column(
        ForeignKey("implementation_runs.id", ondelete="CASCADE")
    )
    repair_round_id: Mapped[str | None] = mapped_column(
        ForeignKey("implementation_repair_rounds.id", ondelete="CASCADE")
    )
    command: Mapped[str] = mapped_column(Text)
    command_hash: Mapped[str] = mapped_column(String(100))
    reason: Mapped[str] = mapped_column(Text, default="")
    impact: Mapped[str] = mapped_column(Text, default="")
    risk: Mapped[str] = mapped_column(String(40), default="approval_required")
    status: Mapped[str] = mapped_column(String(40), default="pending")
    execution_output: Mapped[str] = mapped_column(Text, default="")
    exit_code: Mapped[int | None] = mapped_column(Integer)
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    auto_review: Mapped[Any | None] = mapped_column(JSON)
    auto_reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    source_commit_sha: Mapped[str | None] = mapped_column(String(100))
    contract_fingerprint: Mapped[str] = mapped_column(String(100), default="")
    plan_fingerprint: Mapped[str] = mapped_column(String(100), default="")


class GitCheckpoint(TimestampMixin, Base):
    __tablename__ = "git_checkpoints"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    implementation_id: Mapped[str] = mapped_column(
        ForeignKey("implementation_runs.id", ondelete="CASCADE")
    )
    commit_sha: Mapped[str] = mapped_column(String(100))
    branch: Mapped[str] = mapped_column(String(300))


class ProjectContractRevision(TimestampMixin, Base):
    __tablename__ = "project_contract_revisions"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    revision: Mapped[int] = mapped_column(Integer, default=1)
    source_commit_sha: Mapped[str | None] = mapped_column(String(100))
    fingerprint: Mapped[str] = mapped_column(String(100))
    snapshot: Mapped[Any] = mapped_column(JSON, default=dict)


class InterfaceContractRevision(TimestampMixin, Base):
    __tablename__ = "interface_contract_revisions"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    revision: Mapped[int] = mapped_column(Integer, default=1)
    source_commit_sha: Mapped[str | None] = mapped_column(String(100))
    fingerprint: Mapped[str] = mapped_column(String(100))
    document: Mapped[Any] = mapped_column(JSON, default=dict)


class DeferredInterface(TimestampMixin, Base):
    __tablename__ = "deferred_interfaces"
    __table_args__ = (
        UniqueConstraint(
            "project_id",
            "interface_id",
            "consumer_scope_id",
            name="uq_deferred_interface_consumer",
        ),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    interface_id: Mapped[str] = mapped_column(String(300))
    provider_scope_id: Mapped[str | None] = mapped_column(
        ForeignKey("design_scopes.id", ondelete="SET NULL")
    )
    consumer_scope_id: Mapped[str | None] = mapped_column(
        ForeignKey("design_scopes.id", ondelete="SET NULL")
    )
    signature: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(40), default="stubbed")
    stub_paths: Mapped[Any] = mapped_column(JSON, default=list)
    evidence_paths: Mapped[Any] = mapped_column(JSON, default=list)
    source_run_id: Mapped[str | None] = mapped_column(String)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ContextSummaryCache(TimestampMixin, Base):
    __tablename__ = "context_summary_cache"
    __table_args__ = (
        UniqueConstraint(
            "project_id",
            "content_type",
            "source_fingerprint",
            "prompt_version",
            name="uq_context_summary_source",
        ),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    content_type: Mapped[str] = mapped_column(String(50))
    source_fingerprint: Mapped[str] = mapped_column(String(100))
    prompt_version: Mapped[str] = mapped_column(String(50), default="v1")
    source_refs: Mapped[Any] = mapped_column(JSON, default=list)
    summary: Mapped[str] = mapped_column(Text)
    token_estimate: Mapped[int] = mapped_column(Integer, default=0)


class CapabilityTest(TimestampMixin, Base):
    __tablename__ = "capability_tests"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    capability_id: Mapped[str] = mapped_column(
        ForeignKey("shared_capabilities.id", ondelete="CASCADE")
    )
    test_type: Mapped[str] = mapped_column(String(30))
    test_content: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text, default="")


class CapabilityTestRun(TimestampMixin, Base):
    __tablename__ = "capability_test_runs"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    test_id: Mapped[str] = mapped_column(
        ForeignKey("capability_tests.id", ondelete="CASCADE")
    )
    capability_id: Mapped[str] = mapped_column(
        ForeignKey("shared_capabilities.id", ondelete="CASCADE")
    )
    status: Mapped[str] = mapped_column(String(30))
    output: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    duration_ms: Mapped[int | None] = mapped_column(Integer)
