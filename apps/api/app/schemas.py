from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator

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
    goal: str = ""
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


class OperationLogWrite(BaseModel):
    project_id: str | None = None
    kind: str = "operation"
    status: JobStatus = JobStatus.completed
    message: str = Field(min_length=1, max_length=500)
    error: str | None = None
    result: Any | None = None


class ImplementationPlan(BaseModel):
    title: str = Field(default="", max_length=200)
    summary: str
    files: list[dict[str, Any]]
    commands: list[str]
    tests: list[str]
    owned_paths: list[str] = Field(default_factory=list)
    contract_changes: list[str] = Field(default_factory=list)
    provides: list[str] = Field(default_factory=list)
    requires: list[str] = Field(default_factory=list)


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


class ImplementationRepairPlan(BaseModel):
    diagnosis: str
    files: list[dict[str, Any]]
    commands: list[RepairCommand] = Field(default_factory=list)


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


class ProjectActionPlan(BaseModel):
    title: str = Field(max_length=200)
    summary: str
    files: list[dict[str, Any]]
    commands: list[str] = Field(default_factory=list)
    impact_analysis: dict[str, Any] = Field(default_factory=dict)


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
    max_repairs: int
    last_failure: dict[str, Any] | None
    auto_command_review: bool
    approvals: list[ProjectActionCommandApprovalRead] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class ProjectActionCatalogItem(BaseModel):
    action_type: str
    title: str
    description: str
    button_label: str
    available: bool = True
    requires_license: bool = False
    targets_exist: bool = False
    latest_run: ProjectActionRead | None = None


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
    max_repairs: int = 3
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


class ImplementationBatchRead(ORMModel):
    id: str
    project_id: str
    root_scope_id: str
    status: str
    design_snapshot: dict[str, Any]
    impact_analysis: dict[str, Any]
    contract_fingerprint: str = ""
    tasks: list[ImplementationTaskRead] = Field(default_factory=list)
    dependencies: list[dict[str, str]] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime


class ImplementationQueueUpdate(BaseModel):
    priority: int | None = None
    max_attempts: int | None = Field(default=None, ge=1, le=5)


class SharedResourceWrite(BaseModel):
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
    signature: str = ""
    description: str = ""
    provider: str = ""
    source: str = "manual"
    implementation_status: Literal["planned", "implemented"] = "planned"
    details: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_external_invocation(self) -> "SharedResourceWrite":
        if not self.category.startswith("external_"):
            return self
        location = str(self.details.get("location", "")).strip()
        call_instructions = str(self.details.get("call_instructions", "")).strip()
        if not location:
            raise ValueError("外部能力必须提供入口地址、连接引用或模块位置")
        if not call_instructions:
            raise ValueError("外部能力必须提供明确的调用方式")
        if self.category == "external_grpc":
            grpc_service = str(self.details.get("grpc_service", "")).strip()
            grpc_method = str(self.details.get("grpc_method", "")).strip()
            proto_contract = str(self.details.get("proto_contract", "")).strip()
            if not grpc_service or not grpc_method:
                raise ValueError("外部 gRPC 必须提供服务名和方法名")
            if not proto_contract:
                raise ValueError("外部 gRPC 必须提供 Proto 契约或其明确引用")
        required_fields = {
            "external_graphql": {
                "graphql_operation": "GraphQL 操作或文档",
            },
            "external_websocket": {
                "message_contract": "消息结构",
            },
            "external_webhook": {
                "event_direction": "事件方向",
                "message_contract": "事件负载结构",
            },
            "external_message_queue": {
                "destination": "Topic、Queue 或 Subject",
                "message_contract": "消息结构",
            },
            "external_database": {
                "structure": "数据库、表或字段结构",
            },
            "external_cache": {
                "key_pattern": "Key 命名规则",
                "data_contract": "缓存数据结构",
            },
            "external_object_storage": {
                "container": "Bucket 或 Container",
                "key_pattern": "对象键规则",
            },
            "external_file_transfer": {
                "path_pattern": "远端路径或文件命名规则",
                "file_contract": "文件格式与结构",
            },
            "external_function": {
                "function_runtime": "函数运行环境",
            },
            "external_sdk": {
                "package_name": "SDK 包名",
                "initialization": "初始化方式",
            },
        }
        missing = [
            label
            for field, label in required_fields.get(self.category, {}).items()
            if not str(self.details.get(field, "")).strip()
        ]
        if missing:
            raise ValueError(f"该外部能力还需要提供：{'、'.join(missing)}")
        forbidden = {"password", "api_key", "access_token", "secret", "credential"}
        exposed = [
            key
            for key, value in self.details.items()
            if key.lower() in forbidden and str(value).strip()
        ]
        if exposed:
            raise ValueError("请使用凭据引用字段，不要保存密码、Token 或 API Key 明文")
        return self


class SharedResourceRead(ORMModel):
    id: str
    project_id: str
    stable_key: str
    category: str
    name: str
    signature: str
    description: str
    provider: str
    source: str
    implementation_status: str
    details: dict[str, Any]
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
