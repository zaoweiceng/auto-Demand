import enum
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, Enum, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def new_id() -> str:
    return str(uuid.uuid4())


def utcnow() -> datetime:
    return datetime.now(UTC)


class DesignStatus(str, enum.Enum):
    draft = "draft"
    awaiting_approval = "awaiting_approval"
    approved = "approved"
    stale = "stale"
    implementing = "implementing"
    implemented = "implemented"
    failed = "failed"


class JobStatus(str, enum.Enum):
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

    scopes: Mapped[list["DesignScope"]] = relationship(
        back_populates="project", cascade="all, delete-orphan"
    )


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
    status: Mapped[DesignStatus] = mapped_column(
        Enum(DesignStatus), default=DesignStatus.draft
    )
    revision: Mapped[int] = mapped_column(Integer, default=1)
    viewport: Mapped[Any | None] = mapped_column(JSON)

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
    project_id: Mapped[str | None] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE")
    )
    kind: Mapped[str] = mapped_column(String(80))
    status: Mapped[JobStatus] = mapped_column(Enum(JobStatus), default=JobStatus.queued)
    progress: Mapped[int] = mapped_column(Integer, default=0)
    message: Mapped[str] = mapped_column(Text, default="")
    result: Mapped[Any | None] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(Text)


class ImplementationRun(TimestampMixin, Base):
    __tablename__ = "implementation_runs"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    project_id: Mapped[str] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    scope_id: Mapped[str] = mapped_column(ForeignKey("design_scopes.id", ondelete="CASCADE"))
    job_id: Mapped[str | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"))
    status: Mapped[JobStatus] = mapped_column(Enum(JobStatus), default=JobStatus.queued)
    plan: Mapped[Any] = mapped_column(JSON)
    summary: Mapped[str] = mapped_column(Text, default="")


class CommandRun(TimestampMixin, Base):
    __tablename__ = "command_runs"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    implementation_id: Mapped[str] = mapped_column(
        ForeignKey("implementation_runs.id", ondelete="CASCADE")
    )
    command: Mapped[str] = mapped_column(Text)
    exit_code: Mapped[int | None] = mapped_column(Integer)
    output: Mapped[str] = mapped_column(Text, default="")


class GitCheckpoint(TimestampMixin, Base):
    __tablename__ = "git_checkpoints"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=new_id)
    implementation_id: Mapped[str] = mapped_column(
        ForeignKey("implementation_runs.id", ondelete="CASCADE")
    )
    commit_sha: Mapped[str] = mapped_column(String(100))
    branch: Mapped[str] = mapped_column(String(300))
