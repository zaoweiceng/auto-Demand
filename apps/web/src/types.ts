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
    summary: string;
    files: Array<{ path: string; action: string; content: string }>;
    commands: string[];
    tests: string[];
  };
  summary: string;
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
