export type DesignStatus =
  | "draft"
  | "awaiting_approval"
  | "approved"
  | "stale"
  | "implementing"
  | "implemented"
  | "failed";

export type JobStatus =
  | "queued"
  | "running"
  | "completed"
  | "failed"
  | "cancelled"
  | "interrupted";

export interface AppSettings {
  default_projects_root: string;
  data_dir: string;
  keyring_available: boolean;
  command_auto_review_default: boolean;
}

export interface Provider {
  id: string;
  name: string;
  base_url: string;
  model_name: string;
  is_active: boolean;
  context_window_tokens: number;
  output_reserve_tokens: number;
  has_api_key: boolean;
  last_error?: string;
}

export interface Project {
  id: string;
  name: string;
  slug: string;
  goal: string;
  description: string;
  path: string;
  kind: "new" | "existing";
  share_repository_context: boolean;
  git_branch?: string;
  scan_summary?: {
    files: string[];
    languages: Record<string, number>;
    git: { is_repository: boolean; branch?: string; dirty: boolean };
  };
  created_at: string;
  updated_at: string;
  current_change_set_id?: string;
}

export type NodeKind =
  | "system"
  | "service"
  | "component"
  | "interface"
  | "data"
  | "storage"
  | "external"
  | "function"
  | "type"
  | "variable";

export interface DesignScope {
  id: string;
  project_id: string;
  parent_scope_id?: string;
  display_parent_scope_id?: string;
  source_node_id?: string;
  name: string;
  depth: number;
  display_depth?: number;
  status: DesignStatus;
  revision: number;
  implementation_status?:
    | "not_started"
    | "up_to_date"
    | "changes_pending"
    | "running"
    | "failed";
  implemented_revision?: number;
  viewport?: { x: number; y: number; zoom: number };
  created_at: string;
  updated_at: string;
}

export interface DesignNode {
  id: string;
  scope_id: string;
  node_key: string;
  kind: NodeKind;
  label: string;
  description: string;
  details: Record<string, unknown>;
  position: { x: number; y: number };
  parent_node_id?: string;
  has_children: boolean;
}

export interface DesignEdge {
  id: string;
  scope_id: string;
  source_node_key: string;
  target_node_key: string;
  label: string;
  kind: string;
}

export interface ScopeGraph {
  scope: DesignScope;
  nodes: DesignNode[];
  edges: DesignEdge[];
  breadcrumbs: DesignScope[];
}

export interface NodePayload {
  key: string;
  kind: NodeKind;
  label: string;
  description: string;
  details: Record<string, unknown>;
  position: { x: number; y: number };
  parent_node_id?: string;
  has_children: boolean;
}

export interface EdgePayload {
  source: string;
  target: string;
  label: string;
  kind: string;
}

export interface ProjectDesignExport {
  schema_version: number;
  project: {
    name: string;
    goal: string;
    description: string;
  };
  brief?: Record<string, unknown>;
  plan?: Record<string, unknown>;
  technology?: {
    summary: string;
    items: TechnologyItem[];
  };
  technology_status: "draft" | "approved";
  capabilities: Array<Omit<SharedCapability, "id" | "project_id" | "created_at" | "updated_at">>;
  design: {
    scopes: Array<{
      export_id?: string;
      parent_scope_export_id?: string;
      source_node_export_id?: string;
      name: string;
      depth: number;
      status: DesignStatus;
      revision: number;
      viewport?: Record<string, unknown>;
      implementation_status?: string;
      nodes: Array<NodePayload & { export_id?: string }>;
      edges: EdgePayload[];
    }>;
  };
}

export interface ArchitecturePreview {
  name: string;
  summary: string;
  nodes: NodePayload[];
  edges: EdgePayload[];
}

export interface Job {
  id: string;
  project_id?: string;
  kind: string;
  status: JobStatus;
  progress: number;
  message: string;
  result?: unknown;
  error?: string;
  created_at?: string;
  updated_at?: string;
}

export interface ActionRequest {
  id: string;
  project_id: string;
  action_type: string;
  target_type: string;
  target_id: string;
  idempotency_key: string;
  payload: Record<string, unknown>;
  status:
    | "queued"
    | "running"
    | "succeeded"
    | "failed"
    | "interrupted"
    | "cancelled";
  stage: string;
  progress: number;
  message: string;
  result?: unknown;
  error?: {
    code: string;
    message: string;
    stage: string;
    retryable: boolean;
    context: Record<string, unknown>;
  };
  job_id?: string;
  retryable: boolean;
  recovery_policy: string;
  completed_at?: string;
  created_at: string;
  updated_at: string;
}

export interface ImplementationRun {
  id: string;
  project_id: string;
  scope_id: string;
  job_id?: string;
  status: JobStatus;
  priority: number;
  attempts: number;
  max_attempts: number;
  plan: {
    title?: string;
    summary: string;
    files: Array<{ path: string; action: string; content: string }>;
    validation: ValidationSpec;
    owned_paths?: string[];
    contract_changes?: string[];
    provides?: InterfaceContractRef[];
    requires?: InterfaceContractRef[];
    capability_refs?: string[];
  };
  summary: string;
  stage: ImplementationStage;
  repair_attempts: number;
  max_repairs: number;
  cumulative_repairs: Array<Record<string, unknown>>;
  last_failure?: Record<string, unknown>;
  solution_options: ImplementationSolutionOption[];
  selected_solution?: Record<string, unknown>;
  batch_id?: string;
  design_revision?: number;
  base_commit_sha?: string;
  plan_type?: "full" | "incremental";
  auto_command_review?: boolean;
  planned_commit_sha?: string;
  contract_fingerprint?: string;
  plan_fingerprint?: string;
  contract_repair_attempts?: number;
  created_at: string;
  updated_at: string;
}

export interface ValidationSpec {
  mode: "component" | "project_maintenance" | "project_integration";
  commands: Array<{
    command: string;
    purpose: string;
    paths: string[];
    interface_ids: string[];
  }>;
  test_paths: string[];
  owned_paths: string[];
  interface_ids: string[];
}

export interface InterfaceContractRef {
  interface_id: string;
  owner_scope_id?: string;
  signature: string;
  status: "planned" | "stubbed" | "implemented" | "unknown";
  evidence_paths: string[];
  consumers: string[];
}

export interface InterfaceContractDocument {
  schema_version: number;
  project_id: string;
  project_name: string;
  fingerprint: string;
  modules: Array<{
    scope_id: string;
    name: string;
    implementation_status: string;
    owned_paths: string[];
    provides: string[];
    requires: string[];
  }>;
  interfaces: Array<
    InterfaceContractRef & {
      direction: "provides" | "requires";
      declared_by_scope_id: string;
      fingerprint: string;
    }
  >;
  deferred_interfaces: Array<{
    interface_id: string;
    provider_scope_id?: string;
    consumer_scope_id?: string;
    signature: string;
    status: string;
    stub_paths: string[];
    evidence_paths: string[];
  }>;
}

export type ImplementationStage =
  | "queued"
  | "preparing"
  | "writing"
  | "validating"
  | "repairing"
  | "solution_planning"
  | "waiting_solution"
  | "waiting_approval"
  | "waiting_project_action"
  | "integrating"
  | "completed"
  | "failed";

export interface ImplementationCommandApproval {
  id: string;
  implementation_id: string;
  repair_round_id?: string;
  command: string;
  command_hash: string;
  reason: string;
  impact: string;
  risk: string;
  status:
    | "pending"
    | "approved"
    | "rejected"
    | "executing"
    | "executed"
    | "failed"
    | "expired"
    | "superseded"
    | "stale";
  execution_output: string;
  exit_code?: number;
  executed_at?: string;
  auto_review?: {
    decision: "auto_approve" | "manual_review";
    confidence: "high" | "medium" | "low";
    reason: string;
    safeguards: string[];
  };
  auto_reviewed_at?: string;
  source_commit_sha?: string;
  contract_fingerprint?: string;
  plan_fingerprint?: string;
  created_at: string;
  updated_at: string;
}

export interface ImplementationRepairRound {
  id: string;
  implementation_id: string;
  round_number: number;
  diagnosis: string;
  plan: Record<string, unknown>;
  failure: Record<string, unknown>;
  status: string;
  created_at: string;
  updated_at: string;
}

export interface ImplementationSolutionOption {
  id: string;
  title: string;
  description: string;
  rationale: string;
  tradeoffs: string[];
  action?:
    | "directed_repair"
    | "retry_scoped"
    | "upgrade_project"
    | "upgrade_contract"
    | "provision_environment";
  instruction?: string;
}

export interface ImplementationTask {
  run: ImplementationRun;
  job?: Job;
  commands: Array<{
    id: string;
    command: string;
    exit_code?: number;
    output: string;
    created_at: string;
  }>;
  repairs: ImplementationRepairRound[];
  approvals: ImplementationCommandApproval[];
}

export interface ImplementationBatch {
  id: string;
  project_id: string;
  root_scope_id: string;
  status:
    | "planning"
    | "draft"
    | "queued"
    | "running"
    | "blocked"
    | "completed"
    | "failed";
  design_snapshot: {
    scopes?: Array<{
      scope_id: string;
      parent_scope_id?: string;
      name: string;
      revision: number;
    }>;
  };
  impact_analysis: {
    summary?: string;
    affected?: Array<{ scope_id: string; reason: string }>;
    boundary_failures?: Array<Record<string, unknown>>;
    coordination_conflicts?: string[];
    serialized_write_paths?: string[];
  };
  contract_fingerprint?: string;
  change_set_id?: string;
  tasks: ImplementationTask[];
  dependencies: Array<{
    implementation_id: string;
    depends_on_id: string;
  }>;
  created_at: string;
  updated_at: string;
}

export interface ProjectInitializationRun {
  id: string;
  project_id: string;
  root_scope_id?: string;
  job_id?: string;
  status: JobStatus;
  design_fingerprint: string;
  plan: {
    summary?: string;
    files?: Array<{ path: string; action: string; content: string }>;
  };
  files: string[];
  branch?: string;
  commit_sha?: string;
  created_at: string;
  updated_at: string;
}

export interface DesignRevision {
  id: string;
  revision: number;
  reason: string;
  snapshot: {
    name: string;
    nodes: NodePayload[];
    edges: EdgePayload[];
  };
  created_at: string;
}

export interface TechnologyItem {
  category: string;
  name: string;
  choice: string;
  purpose: string;
}

export interface TechnologyRoute {
  id: string;
  project_id: string;
  revision: number;
  status: "draft" | "approved";
  content: {
    summary: string;
    items: TechnologyItem[];
  };
  created_at: string;
  updated_at: string;
}

export interface CapabilityInstructions {
  signature: string;
  location: string;
  authentication: string;
  credential_ref: string;
  call_instructions: string;
  input_example?: unknown;
  output_schema?: unknown;
  extras: Record<string, unknown>;
}

export interface SharedCapability {
  id: string;
  project_id: string;
  stable_key: string;
  category:
    | "function"
    | "interface"
    | "api"
    | "type"
    | "variable"
    | "external_api"
    | "external_grpc"
    | "external_graphql"
    | "external_websocket"
    | "external_webhook"
    | "external_message_queue"
    | "external_database"
    | "external_cache"
    | "external_object_storage"
    | "external_file_transfer"
    | "external_function"
    | "external_sdk"
    | "other";
  name: string;
  summary: string;
  provider: string;
  source: string;
  status: "ready" | "needs_review";
  implementation_status: "planned" | "implemented";
  instructions?: CapabilityInstructions;
  created_at: string;
  updated_at: string;
}

export interface CapabilityCandidate {
  id: string;
  project_id: string;
  action_request_id?: string;
  category: SharedCapability["category"];
  name: string;
  summary: string;
  provider: string;
  instructions: CapabilityInstructions;
  rationale: string;
  status: "pending" | "accepted" | "rejected";
  created_at: string;
  updated_at: string;
}

export interface ProjectChangeSet {
  id: string;
  project_id: string;
  parent_id?: string;
  source: string;
  instruction: string;
  summary: string;
  status: "draft" | "applied";
  impact_analysis: {
    root_scope_id?: string;
    added_node_keys?: string[];
    removed_node_keys?: string[];
    affected?: Array<{ scope_id: string; reason: string }>;
  };
  design_snapshot: Record<string, unknown>;
  implementation_plan?: unknown;
  implementation_plan_revision: number;
  created_at: string;
  updated_at: string;
}

export interface ChangeSetPlanRevision {
  id: string;
  change_set_id: string;
  parent_id?: string;
  revision: number;
  instruction: string;
  plan: ImplementationBatch;
  created_at: string;
  updated_at: string;
}

export interface ProjectActionApproval {
  id: string;
  project_action_id: string;
  command: string;
  command_hash: string;
  reason: string;
  impact: string;
  risk: string;
  status: string;
  execution_output: string;
  exit_code?: number;
  executed_at?: string;
  created_at: string;
  updated_at: string;
}

export interface ProjectActionRun {
  id: string;
  project_id: string;
  job_id?: string;
  action_type: string;
  instruction: string;
  status: JobStatus;
  stage: string;
  plan: {
    title: string;
    summary: string;
    files: Array<{
      path: string;
      action: "create" | "update" | "delete";
      content: string;
    }>;
    validation: ValidationSpec;
    impact_analysis: {
      documentation_only?: boolean;
      summary?: string;
      affected?: Array<{ scope_id: string; reason: string }>;
    };
    capability_changes: Array<{
      action: "create" | "update" | "delete";
      stable_key?: string;
      capability?: {
        stable_key?: string;
        category: SharedCapability["category"];
        name: string;
        summary: string;
        provider: string;
        source: string;
        status: "ready" | "needs_review";
        implementation_status: "planned" | "implemented";
        instructions: CapabilityInstructions;
      };
      reason: string;
      affected_consumers: string[];
      before_fingerprint?: string;
    }>;
    diagnosis: Record<string, unknown>;
    repair_strategy: string;
  };
  excluded_files: string[];
  source_fingerprint: string;
  impact_analysis: Record<string, unknown>;
  branch?: string;
  commit_sha?: string;
  attempts: number;
  max_attempts: number;
  repair_attempts: number;
  max_repairs: number;
  last_failure?: Record<string, unknown>;
  repair_state: {
    effective_repairs?: number;
    diagnostic_kind?: string;
    related_symbols?: string[];
    evidence_files?: string[];
    strategy?: string;
    progress?: boolean | null;
    expansion_level?: number;
    elapsed_seconds?: number;
  };
  repair_started_at?: string;
  auto_command_review: boolean;
  solution_options: ImplementationSolutionOption[];
  selected_solution?: Record<string, unknown>;
  approvals: ProjectActionApproval[];
  repair_rounds: Array<{
    id: string;
    round_number: number;
    diagnosis: Record<string, unknown>;
    strategy: string;
    evidence: Record<string, unknown>;
    failure_signature: string;
    patch_fingerprint: string;
    plan: Record<string, unknown>;
    validation_result?: Record<string, unknown>;
    progress: boolean;
    status: string;
    created_at: string;
    updated_at: string;
  }>;
  created_at: string;
  updated_at: string;
}

export interface ProjectActionCatalogItem {
  action_type: string;
  title: string;
  description: string;
  button_label: string;
  available: boolean;
  blockers: string[];
  readiness: {
    ready?: boolean;
    blockers?: string[];
    warnings?: string[];
    scope_count?: number;
    unresolved_interface_count?: number;
  };
  requires_license: boolean;
  targets_exist: boolean;
  latest_run?: ProjectActionRun;
}

export interface DesignExpansion {
  id: string;
  project_id: string;
  root_scope_id: string;
  job_id?: string;
  status: JobStatus;
  max_depth: number;
  node_limit: number;
  auto_approve_descendants: boolean;
  processed_nodes: number;
  generated_scopes: number;
  failed_branches: Array<Record<string, unknown>>;
  created_at: string;
  updated_at: string;
}

export type RepositoryAnalysisStatus =
  | "queued"
  | "scanning"
  | "static_ready"
  | "waiting_for_model"
  | "enriching"
  | "finalizing"
  | "completed"
  | "failed"
  | "interrupted";

export interface RepositoryAnalysis {
  id: string;
  project_id: string;
  root_scope_id?: string;
  job_id?: string;
  status: RepositoryAnalysisStatus;
  progress: number;
  message: string;
  total_files: number;
  processed_files: number;
  discovered_nodes: number;
  source_fingerprint: string;
  evidence_snapshot: Record<string, unknown>;
  failed_branches: Array<{
    branch_id?: string;
    path?: string;
    error?: string;
  }>;
  created_at: string;
  updated_at: string;
}

export interface StartupConfig {
  id: string;
  project_id: string;
  name: string;
  command: string;
  working_directory: string;
  service_type: "frontend" | "backend" | "service" | "worker" | "other";
  sort_order: number;
  detected: boolean;
  created_at: string;
  updated_at: string;
}

export interface RuntimeSession {
  id: string;
  project_id: string;
  config_id: string;
  status: JobStatus;
  pid?: number;
  exit_code?: number;
  log_text: string;
  created_at: string;
  updated_at: string;
}

// ── Journey / Readiness / User Decisions / Execution Graph ──

export type UiDetailMode = "novice" | "standard" | "advanced";

export type ProjectReadiness =
  | "bootstrapping"
  | "context_ready"
  | "design_active"
  | "planning_ready"
  | "execution_active";

export type DesignReadiness =
  | "exploring"
  | "structurally_stable"
  | "implementation_ready";

export type ImplementationReadiness = "not_ready" | "draft_ready" | "ready";

export type ExecutionAutonomy = "safe_auto" | "conservative" | "strict";

export type JourneyStage = "project" | "design" | "planning" | "execution";

export type JourneyStatus =
  | "auto_advancing"
  | "waiting_review"
  | "waiting_approval"
  | "blocked"
  | "error"
  | "idle";

export type DecisionType =
  | "design_review"
  | "batch_review"
  | "command_approval"
  | "project_action_approval"
  | "solution_selection"
  | "blocking";

export type DecisionSeverity = "info" | "warning" | "critical";

export interface ReadinessSummary {
  project_readiness: ProjectReadiness;
  design_readiness: DesignReadiness;
  implementation_readiness: ImplementationReadiness;
  execution_autonomy: ExecutionAutonomy;
}

export interface JourneyBlockingReason {
  code: string;
  title: string;
  detail: string;
  auto_actions: string[];
  requires_user_input: boolean;
  dismissible?: boolean;
}

export interface JourneyRecommendedAction {
  title: string;
  description: string;
  action_kind: string;
}

export interface UserDecision {
  id: string;
  decision_type: DecisionType;
  title: string;
  summary: string;
  severity: DecisionSeverity;
  source_kind: string;
  source_id: string;
  recommended_action: string;
  available_actions: Array<{ action: string; label: string } & Record<string, unknown>>;
  requires_user_input: boolean;
  detail_ref: Record<string, unknown>;
}

export interface ProjectJourney {
  project_id: string;
  stage: JourneyStage;
  status: JourneyStatus;
  readiness: ReadinessSummary;
  blocking_reasons: JourneyBlockingReason[];
  recommended_actions: JourneyRecommendedAction[];
  pending_decisions: UserDecision[];
  mode_hints: Record<string, unknown>;
}

export type ExecutionNodeKind =
  | "implementation"
  | "project_action"
  | "decision"
  | "system_activity";

export type ExecutionNodeStatus =
  | "queued"
  | "running"
  | "auto_recovering"
  | "needs_review"
  | "needs_approval"
  | "blocked"
  | "completed"
  | "failed_terminal";

export type ExecutionEdgeKind =
  | "depends_on"
  | "upgraded_to"
  | "blocked_by_decision"
  | "spawned_by_system";

export interface ExecutionGraphNode {
  id: string;
  kind: ExecutionNodeKind;
  title: string;
  summary: string;
  status: ExecutionNodeStatus;
  stage: string;
  severity: DecisionSeverity;
  scope_id?: string | null;
  run_id?: string | null;
  action_id?: string | null;
  decision_id?: string | null;
  readiness?: string | null;
  block_reason?: string | null;
  progress?: number | null;
  detail_ref: Record<string, unknown>;
}

export interface ExecutionGraphEdge {
  source: string;
  target: string;
  kind: ExecutionEdgeKind;
}

export interface ExecutionGraph {
  nodes: ExecutionGraphNode[];
  edges: ExecutionGraphEdge[];
  focus_node_id?: string | null;
  summary: Record<string, number>;
}
