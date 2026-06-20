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
}

export interface Provider {
  id: string;
  name: string;
  base_url: string;
  model_name: string;
  is_active: boolean;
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
  | "type";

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
    commands: string[];
    tests: string[];
    owned_paths?: string[];
    contract_changes?: string[];
    provides?: string[];
    requires?: string[];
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

export type ImplementationStage =
  | "queued"
  | "preparing"
  | "writing"
  | "validating"
  | "repairing"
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
    | "upgrade_contract";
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
  status: "draft" | "queued" | "running" | "blocked" | "completed";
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
  };
  contract_fingerprint?: string;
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

export interface SharedResource {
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
  signature: string;
  description: string;
  provider: string;
  source: string;
  implementation_status: "planned" | "implemented";
  details: Record<string, unknown>;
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
    commands: string[];
    impact_analysis: {
      documentation_only?: boolean;
      summary?: string;
      affected?: Array<{ scope_id: string; reason: string }>;
    };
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
  auto_command_review: boolean;
  approvals: ProjectActionApproval[];
  created_at: string;
  updated_at: string;
}

export interface ProjectActionCatalogItem {
  action_type: string;
  title: string;
  description: string;
  button_label: string;
  available: boolean;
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
