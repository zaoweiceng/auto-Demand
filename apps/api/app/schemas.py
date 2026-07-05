from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator, model_validator

from app.models import DesignStatus, JobStatus


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class SettingsRead(BaseModel):
    default_projects_root: str
    data_dir: str
    keyring_available: bool
    command_auto_review_default: bool = False


class SettingsUpdate(BaseModel):
    default_projects_root: str
    command_auto_review_default: bool | None = None


class ProviderWrite(BaseModel):
    name: str = "OpenAI Compatible"
    base_url: HttpUrl
    model_name: str = Field(min_length=1, max_length=200)
    api_key: str | None = Field(default=None, min_length=1)
    context_window_tokens: int = Field(default=128000, ge=4096, le=2_000_000)
    output_reserve_tokens: int = Field(default=8000, ge=512, le=200_000)


class ProviderRead(ORMModel):
    id: str
    name: str
    base_url: str
    model_name: str
    is_active: bool
    context_window_tokens: int
    output_reserve_tokens: int
    has_api_key: bool = False
    last_error: str | None = None


class CapabilityInstructions(BaseModel):
    signature: str = ""
    location: str = ""
    authentication: str = ""
    credential_ref: str = ""
    call_instructions: str = ""
    input_example: Any | None = None
    output_schema: Any | None = None
    extras: dict[str, Any] = Field(default_factory=dict)


CAPABILITY_CATEGORIES = {
    "function",
    "interface",
    "api",
    "type",
    "variable",
    "external_api",
    "external_grpc",
    "external_graphql",
    "external_websocket",
    "external_webhook",
    "external_message_queue",
    "external_database",
    "external_cache",
    "external_object_storage",
    "external_file_transfer",
    "external_function",
    "external_sdk",
    "other",
}


def normalize_capability_category(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    normalized = value.strip().casefold().replace("-", "_").replace(" ", "_")
    aliases = {
        "project_api": "api",
        "api": "api",
        "grpc": "external_grpc",
        "graphql": "external_graphql",
        "websocket": "external_websocket",
        "webhook": "external_webhook",
        "message_queue": "external_message_queue",
        "database": "external_database",
        "cache": "external_cache",
        "object_storage": "external_object_storage",
        "file_transfer": "external_file_transfer",
        "sdk": "external_sdk",
        "项目_api": "api",
        "外部_api": "external_api",
    }
    return aliases.get(normalized, normalized)


class SharedCapabilityWrite(BaseModel):
    stable_key: str | None = None
    category: Literal[
        "function",
        "interface",
        "api",
        "type",
        "variable",
        "external_api",
        "external_grpc",
        "external_graphql",
        "external_websocket",
        "external_webhook",
        "external_message_queue",
        "external_database",
        "external_cache",
        "external_object_storage",
        "external_file_transfer",
        "external_function",
        "external_sdk",
        "other",
    ]
    name: str = Field(min_length=1, max_length=250)
    summary: str = ""
    provider: str = ""
    source: str = "manual"
    status: Literal["ready", "needs_review"] = "ready"
    implementation_status: Literal["planned", "implemented"] = "planned"
    availability_status: Literal["unknown", "available", "unavailable"] = "unknown"
    bound_scope_id: str | None = None
    instructions: CapabilityInstructions = Field(default_factory=CapabilityInstructions)

    @field_validator("category", mode="before")
    @classmethod
    def normalize_category(cls, value: Any) -> Any:
        return normalize_capability_category(value)

    @model_validator(mode="after")
    def validate_capability(self) -> "SharedCapabilityWrite":
        if self.category.startswith("external_") and self.status == "ready":
            if not self.instructions.location.strip():
                raise ValueError("外部能力必须提供入口地址、连接引用或模块位置")
            if not self.instructions.call_instructions.strip():
                raise ValueError("外部能力必须提供明确的调用方式")
        required_extras = {
            "external_grpc": {
                "grpc_service": "服务名",
                "grpc_method": "方法名",
                "proto_contract": "Proto 契约",
            },
            "external_graphql": {"graphql_operation": "GraphQL 操作或文档"},
            "external_message_queue": {"destination": "Topic、Queue 或 Subject"},
            "external_object_storage": {"container": "Bucket 或 Container"},
            "external_sdk": {"package_name": "SDK 包名"},
        }
        missing = [
            label
            for key, label in required_extras.get(self.category, {}).items()
            if not str(self.instructions.extras.get(key, "")).strip()
        ]
        if missing and self.status == "ready":
            raise ValueError(f"该外部能力还需要提供：{'、'.join(missing)}")
        forbidden = {"password", "api_key", "access_token", "secret", "credential"}
        exposed = [
            key
            for key, value in self.instructions.extras.items()
            if key.lower() in forbidden and str(value).strip()
        ]
        if exposed:
            raise ValueError("请使用凭据引用字段，不要保存密码、Token 或 API Key 明文")
        return self


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    goal: str = ""
    description: str = ""
    path: str | None = None
    kind: Literal["new", "existing"] = "new"
    share_repository_context: bool = False
    capabilities: list[SharedCapabilityWrite] = Field(default_factory=list)
    design_import: "ProjectDesignExport | None" = None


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
    current_change_set_id: str | None = None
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


class TechnologyItem(BaseModel):
    category: str
    name: str
    choice: str
    purpose: str = ""


class TechnologyContent(BaseModel):
    summary: str
    items: list[TechnologyItem]


class TechnologyRouteRead(ORMModel):
    id: str
    project_id: str
    revision: int
    status: str
    content: TechnologyContent
    created_at: datetime
    updated_at: datetime


class TechnologyRouteUpdate(BaseModel):
    content: TechnologyContent


class DesignExportNode(BaseModel):
    export_id: str | None = None
    key: str
    kind: str
    label: str
    description: str = ""
    details: dict[str, Any] = Field(default_factory=dict)
    position: dict[str, Any] = Field(default_factory=dict)
    parent_node_id: str | None = None
    has_children: bool = False


class DesignExportEdge(BaseModel):
    source: str
    target: str
    label: str = ""
    kind: str = "dependency"


class DesignExportScope(BaseModel):
    export_id: str | None = None
    parent_scope_export_id: str | None = None
    source_node_export_id: str | None = None
    name: str
    depth: int = 0
    status: str = "awaiting_approval"
    revision: int = 1
    viewport: dict[str, Any] | None = None
    implementation_status: str = "not_started"
    nodes: list[DesignExportNode] = Field(default_factory=list)
    edges: list[DesignExportEdge] = Field(default_factory=list)


class ProjectDesignMetadata(BaseModel):
    name: str
    goal: str = ""
    description: str = ""


class ProjectDesignGraphExport(BaseModel):
    scopes: list[DesignExportScope] = Field(default_factory=list)


class ProjectDesignExport(BaseModel):
    schema_version: int = 1
    project: ProjectDesignMetadata
    brief: dict[str, Any] | None = None
    plan: dict[str, Any] | None = None
    technology: TechnologyContent | None = None
    technology_status: Literal["draft", "approved"] = "draft"
    capabilities: list[SharedCapabilityWrite] = Field(default_factory=list)
    design: ProjectDesignGraphExport = Field(default_factory=ProjectDesignGraphExport)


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
        "variable",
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
    display_parent_scope_id: str | None = None
    source_node_id: str | None
    name: str
    depth: int
    display_depth: int | None = None
    status: DesignStatus
    revision: int
    implementation_status: str = "not_started"
    implemented_revision: int | None = None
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
    recursive: bool = True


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


class ActionRequestRead(ORMModel):
    id: str
    project_id: str
    action_type: str
    target_type: str
    target_id: str
    idempotency_key: str
    payload: dict[str, Any]
    status: str
    stage: str
    progress: int
    message: str
    result: Any | None
    error: dict[str, Any] | None
    job_id: str | None
    retryable: bool
    recovery_policy: str
    completed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class OperationLogWrite(BaseModel):
    project_id: str | None = None
    kind: str = "operation"
    status: JobStatus = JobStatus.completed
    message: str = Field(min_length=1, max_length=500)
    error: str | None = None
    result: Any | None = None


class ValidationCommand(BaseModel):
    command: str
    purpose: str = ""
    paths: list[str] = Field(default_factory=list)
    interface_ids: list[str] = Field(default_factory=list)


class ValidationSpec(BaseModel):
    mode: Literal["component", "project_maintenance", "project_integration"]
    commands: list[ValidationCommand] = Field(default_factory=list)
    test_paths: list[str] = Field(default_factory=list)
    owned_paths: list[str] = Field(default_factory=list)
    interface_ids: list[str] = Field(default_factory=list)


class InterfaceContractRef(BaseModel):
    interface_id: str = Field(min_length=1, max_length=300)
    owner_scope_id: str | None = None
    signature: str = ""
    status: Literal["planned", "stubbed", "implemented", "unknown"] = "planned"
    evidence_paths: list[str] = Field(default_factory=list)
    consumers: list[str] = Field(default_factory=list)


class TaskBoundaryDecision(BaseModel):
    candidate_id: str
    path: str
    problem: str
    allow: bool
    classification: Literal[
        "task_area",
        "project_context",
        "shared_contract",
        "cross_scope_required",
        "other_module",
        "unsafe",
    ] = "project_context"
    reason: str
    owner_scope_id: str | None = None
    boundary: str | None = None


class TaskBoundaryAssessment(BaseModel):
    decisions: list[TaskBoundaryDecision]


class DependencyBoundaryAssessment(BaseModel):
    crosses_boundary: bool
    boundary_files: list[str] = Field(default_factory=list)
    reason: str
    recommendation: Literal["upgrade_to_dependency_audit", "safe"] = "safe"


class ImplementationPlan(BaseModel):
    title: str = Field(default="", max_length=200)
    summary: str
    files: list[dict[str, Any]]
    validation: ValidationSpec = Field(
        default_factory=lambda: ValidationSpec(mode="component")
    )
    owned_paths: list[str] = Field(default_factory=list)
    contract_changes: list[str] = Field(default_factory=list)
    provides: list[InterfaceContractRef] = Field(default_factory=list)
    requires: list[InterfaceContractRef] = Field(default_factory=list)
    capability_refs: list[str] = Field(default_factory=list)
    boundary_decisions: list[TaskBoundaryDecision] = Field(default_factory=list)


class RepairCommand(BaseModel):
    command: str
    reason: str
    impact: str = ""


class CommandRiskDecision(BaseModel):
    command: str
    risk: Literal["safe", "approval_required", "forbidden"]
    reason: str
    impact: str = ""


class CommandRiskAssessment(BaseModel):
    decisions: list[CommandRiskDecision]


class ValidationContextPathDecision(BaseModel):
    path: str
    allow: bool
    reason: str
    classification: Literal[
        "task_area",
        "project_context",
        "shared_contract",
        "other_module",
        "unsafe",
    ] = "project_context"


class ValidationContextPathAssessment(BaseModel):
    decisions: list[ValidationContextPathDecision]


class ValidationStrategyCommand(BaseModel):
    command: str
    purpose: str


class ValidationStrategyRecommendation(BaseModel):
    recommended_commands: list[ValidationStrategyCommand] = Field(default_factory=list)
    avoid_commands: list[str] = Field(default_factory=list)
    notes: str = ""


class ImplementationRepairPlan(BaseModel):
    diagnosis: str
    files: list[dict[str, Any]]
    commands: list[RepairCommand] = Field(default_factory=list)
    evidence: dict[str, Any] = Field(default_factory=dict)
    strategy: str = ""


class ImplementationSolutionOption(BaseModel):
    id: str
    title: str
    description: str
    rationale: str
    tradeoffs: list[str] = Field(default_factory=list)
    action: Literal[
        "directed_repair",
        "retry_scoped",
        "upgrade_project",
        "upgrade_contract",
        "provision_environment",
    ] = "directed_repair"
    instruction: str = ""


class ImplementationSolutionOptions(BaseModel):
    summary: str
    options: list[ImplementationSolutionOption] = Field(min_length=2, max_length=5)


class ImplementationSolutionSelection(BaseModel):
    option_id: str | None = None
    custom_solution: str | None = Field(default=None, min_length=3, max_length=5000)

    @model_validator(mode="after")
    def exactly_one_solution(self) -> "ImplementationSolutionSelection":
        if bool(self.option_id) == bool(self.custom_solution):
            raise ValueError("必须选择一个候选方案或填写自定义方案")
        return self


class ImplementationCommandRevisionRequest(BaseModel):
    suggestion: str = Field(min_length=3, max_length=5000)


class ProjectInitializationPlan(BaseModel):
    summary: str
    files: list[dict[str, Any]]


class ProjectInitializationRead(ORMModel):
    id: str
    project_id: str
    root_scope_id: str | None
    job_id: str | None
    status: JobStatus
    design_fingerprint: str
    plan: dict[str, Any]
    files: list[str]
    branch: str | None
    commit_sha: str | None
    created_at: datetime
    updated_at: datetime


class ProjectActionPreviewRequest(BaseModel):
    action_type: str = Field(min_length=1, max_length=80)
    instruction: str = Field(default="", max_length=10_000)
    license_type: str | None = Field(default=None, max_length=100)


class ProjectActionRegenerateRequest(BaseModel):
    instruction: str = Field(default="", max_length=10_000)
    excluded_files: list[str] = Field(default_factory=list)


class ProjectActionApproveRequest(BaseModel):
    excluded_files: list[str] = Field(default_factory=list)
    auto_command_review: bool = False


class CapabilityChange(BaseModel):
    action: Literal["create", "update", "delete"]
    stable_key: str | None = None
    capability: SharedCapabilityWrite | None = None
    reason: str = ""
    affected_consumers: list[str] = Field(default_factory=list)
    before_fingerprint: str | None = None

    @model_validator(mode="after")
    def validate_change(self) -> "CapabilityChange":
        if self.action == "create" and not self.capability:
            raise ValueError("新增共享能力必须提供完整定义")
        if self.action in {"update", "delete"} and not self.stable_key:
            raise ValueError("更新或删除共享能力必须提供 stable_key")
        if self.action == "update" and not self.capability:
            raise ValueError("更新共享能力必须提供完整定义")
        return self


class ProjectActionPlan(BaseModel):
    title: str = Field(max_length=200)
    summary: str
    files: list[dict[str, Any]]
    validation: ValidationSpec = Field(
        default_factory=lambda: ValidationSpec(mode="project_maintenance")
    )
    impact_analysis: dict[str, Any] = Field(default_factory=dict)
    capability_changes: list[CapabilityChange] = Field(default_factory=list)
    diagnosis: dict[str, Any] = Field(default_factory=dict)
    repair_strategy: str = ""


class ProjectActionCommandApprovalRead(ORMModel):
    id: str
    project_action_id: str
    command: str
    command_hash: str
    reason: str
    impact: str
    risk: str
    status: str
    execution_output: str
    exit_code: int | None
    executed_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ProjectActionRepairRoundRead(ORMModel):
    id: str
    project_action_id: str
    round_number: int
    diagnosis: dict[str, Any]
    strategy: str
    evidence: dict[str, Any]
    failure_signature: str
    patch_fingerprint: str
    plan: dict[str, Any]
    validation_result: Any | None
    progress: bool
    status: str
    created_at: datetime
    updated_at: datetime


class ProjectActionRead(ORMModel):
    id: str
    project_id: str
    job_id: str | None
    action_type: str
    instruction: str
    status: JobStatus
    stage: str
    plan: dict[str, Any]
    excluded_files: list[str]
    source_fingerprint: str
    impact_analysis: dict[str, Any]
    branch: str | None
    commit_sha: str | None
    attempts: int
    max_attempts: int
    repair_attempts: int
    max_repairs: int = 8
    last_failure: dict[str, Any] | None
    repair_state: dict[str, Any] = Field(default_factory=dict)
    repair_started_at: datetime | None = None
    auto_command_review: bool
    solution_options: list[dict[str, Any]] = Field(default_factory=list)
    selected_solution: dict[str, Any] | None = None
    approvals: list[ProjectActionCommandApprovalRead] = Field(default_factory=list)
    repair_rounds: list[ProjectActionRepairRoundRead] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class ProjectActionCatalogItem(BaseModel):
    action_type: str
    title: str
    description: str
    button_label: str
    available: bool = True
    blockers: list[str] = Field(default_factory=list)
    readiness: dict[str, Any] = Field(default_factory=dict)
    requires_license: bool = False
    targets_exist: bool = False
    latest_run: ProjectActionRead | None = None


class ProjectActionAutoReviewUpdate(BaseModel):
    enabled: bool


class ProjectActionSolutionSelection(BaseModel):
    option_id: str | None = None
    custom_solution: str | None = Field(default=None, min_length=3, max_length=5000)

    @model_validator(mode="after")
    def exactly_one_solution(self) -> "ProjectActionSolutionSelection":
        if bool(self.option_id) == bool(self.custom_solution):
            raise ValueError("必须选择一个候选方案或填写自定义方案")
        return self


class ImplementationBatchPreviewRequest(BaseModel):
    instruction: str = ""


class ImplementationBatchRegenerateRequest(BaseModel):
    instruction: str = ""


class ImplementationImpactItem(BaseModel):
    scope_id: str
    reason: str


class ImplementationImpactAnalysis(BaseModel):
    summary: str
    affected: list[ImplementationImpactItem]


class ImplementationRunRead(ORMModel):
    id: str
    project_id: str
    scope_id: str
    job_id: str | None
    status: JobStatus
    priority: int = 0
    attempts: int = 0
    max_attempts: int = 3
    plan: dict[str, Any]
    summary: str
    stage: str = "queued"
    repair_attempts: int = 0
    max_repairs: int = 8
    cumulative_repairs: list[dict[str, Any]] = Field(default_factory=list)
    last_failure: dict[str, Any] | None = None
    solution_options: list[dict[str, Any]] = Field(default_factory=list)
    selected_solution: dict[str, Any] | None = None
    batch_id: str | None = None
    design_revision: int = 1
    base_commit_sha: str | None = None
    plan_type: str = "full"
    auto_command_review: bool = False
    planned_commit_sha: str | None = None
    contract_fingerprint: str = ""
    plan_fingerprint: str = ""
    contract_repair_attempts: int = 0
    created_at: datetime
    updated_at: datetime


class ImplementationCommandApprovalRead(ORMModel):
    id: str
    implementation_id: str
    repair_round_id: str | None
    command: str
    command_hash: str
    reason: str
    impact: str
    risk: str
    status: str
    execution_output: str
    exit_code: int | None
    executed_at: datetime | None
    created_at: datetime
    updated_at: datetime
    auto_review: dict[str, Any] | None = None
    auto_reviewed_at: datetime | None = None
    source_commit_sha: str | None = None
    contract_fingerprint: str = ""
    plan_fingerprint: str = ""


class ImplementationAutoReviewUpdate(BaseModel):
    enabled: bool


class CommandAutoReviewDecision(BaseModel):
    decision: Literal["auto_approve", "manual_review"]
    confidence: Literal["high", "medium", "low"]
    reason: str
    safeguards: list[str] = Field(default_factory=list)


class ImplementationRepairRoundRead(ORMModel):
    id: str
    implementation_id: str
    round_number: int
    diagnosis: str
    plan: dict[str, Any]
    failure: dict[str, Any]
    status: str
    created_at: datetime
    updated_at: datetime


class ImplementationTaskRead(BaseModel):
    run: ImplementationRunRead
    job: JobRead | None
    commands: list[dict[str, Any]]
    repairs: list[ImplementationRepairRoundRead]
    approvals: list[ImplementationCommandApprovalRead]
    readiness: str | None = None
    block_reason: str | None = None
    next_action: str | None = None


class ImplementationBatchRead(ORMModel):
    id: str
    project_id: str
    root_scope_id: str
    status: str
    design_snapshot: dict[str, Any]
    impact_analysis: dict[str, Any]
    contract_fingerprint: str = ""
    change_set_id: str | None = None
    tasks: list[ImplementationTaskRead] = Field(default_factory=list)
    dependencies: list[dict[str, str]] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class ImplementationQueueUpdate(BaseModel):
    priority: int | None = None
    max_attempts: int | None = Field(default=None, ge=1, le=5)


class SharedCapabilityRead(ORMModel):
    id: str
    project_id: str
    stable_key: str
    category: str
    name: str
    summary: str
    provider: str
    source: str
    status: str
    implementation_status: str
    availability_status: str
    bound_scope_id: str | None = None
    created_at: datetime
    updated_at: datetime


class SharedCapabilityDetail(SharedCapabilityRead):
    instructions: dict[str, Any]


class CapabilityCandidateRead(ORMModel):
    id: str
    project_id: str
    action_request_id: str | None
    category: str
    name: str
    summary: str
    provider: str
    instructions: dict[str, Any]
    rationale: str
    status: str
    created_at: datetime
    updated_at: datetime


class CapabilitySelection(BaseModel):
    stable_keys: list[str] = Field(default_factory=list, max_length=20)
    reason: str = ""


class ExtractedCapability(BaseModel):
    category: str
    name: str
    summary: str = ""
    provider: str = ""
    instructions: dict[str, Any] = Field(default_factory=dict)
    rationale: str = ""

    @field_validator("category", mode="before")
    @classmethod
    def normalize_category(cls, value: Any) -> Any:
        normalized = normalize_capability_category(value)
        return normalized if normalized in CAPABILITY_CATEGORIES else "other"


class CapabilityExtraction(BaseModel):
    candidates: list[ExtractedCapability] = Field(default_factory=list, max_length=20)


class ProjectChangeSetPreview(BaseModel):
    scope_id: str
    nodes: list[NodePayload] | None = None
    edges: list[EdgePayload] | None = None
    viewport: dict[str, Any] | None = None
    instruction: str = ""
    source: Literal["canvas", "natural_language", "restore"] = "canvas"


class ProjectChangeSetRead(ORMModel):
    id: str
    project_id: str
    parent_id: str | None
    source: str
    instruction: str
    summary: str
    status: str
    impact_analysis: dict[str, Any]
    design_snapshot: dict[str, Any]
    implementation_plan: Any | None
    implementation_plan_revision: int
    current_plan_revision_id: str | None = None
    created_at: datetime
    updated_at: datetime


class ChangeSetPlanRevision(BaseModel):
    instruction: str = ""


class ChangeSetPlanRevisionRead(ORMModel):
    id: str
    change_set_id: str
    parent_id: str | None
    revision: int
    instruction: str
    plan: dict[str, Any]
    created_at: datetime
    updated_at: datetime


class DesignExpansionRead(ORMModel):
    id: str
    project_id: str
    root_scope_id: str
    job_id: str | None
    status: JobStatus
    max_depth: int
    node_limit: int
    auto_approve_descendants: bool
    processed_nodes: int
    generated_scopes: int
    failed_branches: list[dict[str, Any]]
    created_at: datetime
    updated_at: datetime


class DesignExpansionRetryRequest(BaseModel):
    max_depth: int | None = Field(default=None, ge=1, le=128)
    node_limit: int | None = Field(default=None, ge=10, le=5000)


class RepositoryAnalysisRead(ORMModel):
    id: str
    project_id: str
    root_scope_id: str | None
    job_id: str | None
    status: str
    progress: int
    message: str
    total_files: int
    processed_files: int
    discovered_nodes: int
    source_fingerprint: str
    evidence_snapshot: dict[str, Any]
    failed_branches: list[dict[str, Any]]
    created_at: datetime
    updated_at: datetime


class RepositoryAnalysisRetryRequest(BaseModel):
    branch_ids: list[str] = Field(default_factory=list)


class StartupConfigWrite(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    command: str = Field(min_length=1)
    working_directory: str = "."
    service_type: Literal["frontend", "backend", "service", "worker", "other"] = "service"
    sort_order: int = 0


class StartupConfigRead(ORMModel):
    id: str
    project_id: str
    name: str
    command: str
    working_directory: str
    service_type: str
    sort_order: int
    detected: bool
    created_at: datetime
    updated_at: datetime


class RuntimeSessionRead(ORMModel):
    id: str
    project_id: str
    config_id: str
    status: JobStatus
    pid: int | None
    exit_code: int | None
    log_text: str
    created_at: datetime
    updated_at: datetime


class DirectoryEntry(BaseModel):
    name: str
    path: str
    is_git_repository: bool


# ── Capability Test Schemas ──


class CapabilityTestCreate(BaseModel):
    test_type: Literal["http", "grpc", "custom"]
    test_content: str = Field(min_length=1)
    description: str = ""


class CapabilityTestRead(ORMModel):
    id: str
    capability_id: str
    test_type: str
    test_content: str
    description: str
    created_at: datetime
    updated_at: datetime


class CapabilityTestRunRead(ORMModel):
    id: str
    test_id: str
    capability_id: str
    status: str
    output: str | None = None
    error: str | None = None
    duration_ms: int | None = None
    created_at: datetime


class CapabilityBindRequest(BaseModel):
    scope_id: str = Field(min_length=1)


# ── Journey / Readiness / User Decisions / Execution Graph ──


ProjectReadiness = Literal[
    "bootstrapping",
    "context_ready",
    "design_active",
    "planning_ready",
    "execution_active",
]
DesignReadiness = Literal[
    "exploring",
    "structurally_stable",
    "implementation_ready",
]
ImplementationReadiness = Literal[
    "not_ready",
    "draft_ready",
    "ready",
]
ExecutionAutonomy = Literal[
    "safe_auto",
    "conservative",
    "strict",
]
JourneyStage = Literal["project", "design", "planning", "execution"]
JourneyStatus = Literal[
    "auto_advancing",
    "waiting_review",
    "waiting_approval",
    "blocked",
    "error",
    "idle",
]
DecisionType = Literal[
    "design_review",
    "batch_review",
    "command_approval",
    "project_action_approval",
    "solution_selection",
    "blocking",
]
DecisionSeverity = Literal["info", "warning", "critical"]


class ReadinessSummary(BaseModel):
    project_readiness: ProjectReadiness
    design_readiness: DesignReadiness
    implementation_readiness: ImplementationReadiness
    execution_autonomy: ExecutionAutonomy


class JourneyBlockingReason(BaseModel):
    code: str
    title: str
    detail: str = ""
    auto_actions: list[str] = Field(default_factory=list)
    requires_user_input: bool = False
    dismissible: bool = False


class JourneyRecommendedAction(BaseModel):
    title: str
    description: str = ""
    action_kind: str


class UserDecision(BaseModel):
    id: str
    decision_type: DecisionType
    title: str
    summary: str = ""
    severity: DecisionSeverity = "info"
    source_kind: str
    source_id: str
    recommended_action: str = ""
    available_actions: list[dict[str, Any]] = Field(default_factory=list)
    requires_user_input: bool = True
    detail_ref: dict[str, Any] = Field(default_factory=dict)


class ProjectJourney(BaseModel):
    project_id: str
    stage: JourneyStage
    status: JourneyStatus
    readiness: ReadinessSummary
    blocking_reasons: list[JourneyBlockingReason] = Field(default_factory=list)
    recommended_actions: list[JourneyRecommendedAction] = Field(default_factory=list)
    pending_decisions: list[UserDecision] = Field(default_factory=list)
    mode_hints: dict[str, Any] = Field(default_factory=dict)


ExecutionNodeKind = Literal[
    "implementation",
    "project_action",
    "decision",
    "system_activity",
]
ExecutionNodeStatus = Literal[
    "queued",
    "running",
    "auto_recovering",
    "needs_review",
    "needs_approval",
    "blocked",
    "completed",
    "failed_terminal",
]
ExecutionEdgeKind = Literal[
    "depends_on",
    "upgraded_to",
    "blocked_by_decision",
    "spawned_by_system",
]


class ExecutionGraphNode(BaseModel):
    id: str
    kind: ExecutionNodeKind
    title: str
    summary: str = ""
    status: ExecutionNodeStatus
    stage: str = ""
    severity: DecisionSeverity = "info"
    scope_id: str | None = None
    run_id: str | None = None
    action_id: str | None = None
    decision_id: str | None = None
    readiness: str | None = None
    block_reason: str | None = None
    progress: int | None = None
    detail_ref: dict[str, Any] = Field(default_factory=dict)


class ExecutionGraphEdge(BaseModel):
    source: str
    target: str
    kind: ExecutionEdgeKind


class ExecutionGraph(BaseModel):
    nodes: list[ExecutionGraphNode] = Field(default_factory=list)
    edges: list[ExecutionGraphEdge] = Field(default_factory=list)
    focus_node_id: str | None = None
    summary: dict[str, int] = Field(default_factory=dict)
