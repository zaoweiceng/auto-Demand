from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl

from app.models import DesignStatus, JobStatus


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class SettingsRead(BaseModel):
    default_projects_root: str
    data_dir: str
    keyring_available: bool


class SettingsUpdate(BaseModel):
    default_projects_root: str


class ProviderWrite(BaseModel):
    name: str = "OpenAI Compatible"
    base_url: HttpUrl
    model_name: str = Field(min_length=1, max_length=200)
    api_key: str | None = Field(default=None, min_length=1)


class ProviderRead(ORMModel):
    id: str
    name: str
    base_url: str
    model_name: str
    is_active: bool
    has_api_key: bool = False
    last_error: str | None = None


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    goal: str = Field(min_length=1)
    description: str = ""
    path: str | None = None
    kind: Literal["new", "existing"] = "new"
    share_repository_context: bool = False


class ProjectUpdate(BaseModel):
    name: str | None = None
    goal: str | None = None
    description: str | None = None


class ProjectRead(ORMModel):
    id: str
    name: str
    slug: str
    goal: str
    description: str
    path: str
    kind: str
    share_repository_context: bool
    git_branch: str | None
    scan_summary: Any | None
    created_at: datetime
    updated_at: datetime


class BriefContent(BaseModel):
    summary: str
    goals: list[str]
    users: list[str]
    functional_requirements: list[str]
    non_functional_requirements: list[str]
    constraints: list[str]
    risks: list[str]
    acceptance_criteria: list[str]


class PlanPhase(BaseModel):
    name: str
    objective: str
    deliverables: list[str]
    validation: list[str]


class PlanContent(BaseModel):
    overview: str
    architecture_principles: list[str]
    phases: list[PlanPhase]


class NodePayload(BaseModel):
    key: str
    kind: Literal[
        "system",
        "service",
        "component",
        "interface",
        "data",
        "storage",
        "external",
        "function",
        "type",
    ]
    label: str
    description: str = ""
    details: dict[str, Any] = Field(default_factory=dict)
    position: dict[str, float] = Field(default_factory=dict)
    parent_node_id: str | None = None
    has_children: bool = False


class EdgePayload(BaseModel):
    source: str
    target: str
    label: str = ""
    kind: str = "dependency"


class ArchitecturePayload(BaseModel):
    name: str
    summary: str
    nodes: list[NodePayload]
    edges: list[EdgePayload]


class ScopeRead(ORMModel):
    id: str
    project_id: str
    parent_scope_id: str | None
    source_node_id: str | None
    name: str
    depth: int
    status: DesignStatus
    revision: int
    viewport: dict[str, Any] | None
    created_at: datetime
    updated_at: datetime


class NodeRead(ORMModel):
    id: str
    scope_id: str
    node_key: str
    kind: str
    label: str
    description: str
    details: dict[str, Any]
    position: dict[str, Any]
    parent_node_id: str | None
    has_children: bool


class EdgeRead(ORMModel):
    id: str
    scope_id: str
    source_node_key: str
    target_node_key: str
    label: str
    kind: str


class ScopeGraph(BaseModel):
    scope: ScopeRead
    nodes: list[NodeRead]
    edges: list[EdgeRead]
    breadcrumbs: list[ScopeRead] = Field(default_factory=list)


class ScopeGraphUpdate(BaseModel):
    nodes: list[NodePayload]
    edges: list[EdgePayload]
    viewport: dict[str, Any] | None = None
    reason: str = "人工编辑"


class GenerateScopeRequest(BaseModel):
    source_node_key: str | None = None


class RedesignRequest(BaseModel):
    instruction: str = Field(min_length=1)
    apply: bool = False


class ApprovalRequest(BaseModel):
    note: str = ""


class JobRead(ORMModel):
    id: str
    project_id: str | None
    kind: str
    status: JobStatus
    progress: int
    message: str
    result: Any | None
    error: str | None
    created_at: datetime
    updated_at: datetime


class OperationLogWrite(BaseModel):
    project_id: str | None = None
    kind: str = "operation"
    status: JobStatus = JobStatus.completed
    message: str = Field(min_length=1, max_length=500)
    error: str | None = None
    result: Any | None = None


class ImplementationPlan(BaseModel):
    summary: str
    files: list[dict[str, Any]]
    commands: list[str]
    tests: list[str]


class ImplementationPreviewRequest(BaseModel):
    scope_id: str


class ImplementationApproveRequest(BaseModel):
    run_id: str


class ImplementationRunRead(ORMModel):
    id: str
    project_id: str
    scope_id: str
    job_id: str | None
    status: JobStatus
    plan: dict[str, Any]
    summary: str
    created_at: datetime
    updated_at: datetime


class DirectoryEntry(BaseModel):
    name: str
    path: str
    is_git_repository: bool
