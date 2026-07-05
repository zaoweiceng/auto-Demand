import type {
  ActionRequest,
  AppSettings,
  ArchitecturePreview,
  DesignRevision,
  DesignScope,
  DesignExpansion,
  ImplementationRun,
  ImplementationBatch,
  ImplementationTask,
  InterfaceContractDocument,
  Job,
	  Project,
	  ProjectActionCatalogItem,
	  ProjectActionRun,
	  ProjectDesignExport,
	  ProjectInitializationRun,
  Provider,
  RepositoryAnalysis,
  ScopeGraph,
  RuntimeSession,
  CapabilityCandidate,
  ChangeSetPlanRevision,
  ProjectChangeSet,
  SharedCapability,
  StartupConfig,
  TechnologyRoute,
  TechnologyItem,
  ProjectJourney,
  UserDecision,
  ExecutionGraph,
} from "./types";
import i18n from "./i18n";

const API = "/api/v1";

function idempotencyKey(prefix: string): string {
  return `${prefix}:${crypto.randomUUID()}`;
}

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
}

function formatLocation(value: unknown): string {
  if (!Array.isArray(value)) return "";
  return value
    .filter((item) => item !== "body" && item !== "query" && item !== "path")
    .map((item) => String(item))
    .join(".");
}

export function formatApiErrorDetail(detail: unknown, fallback: string): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    const items = detail
      .map((item) => formatApiErrorDetail(item, ""))
      .filter(Boolean);
    return items.length ? items.join("；") : fallback;
  }
  if (detail && typeof detail === "object") {
    const record = detail as Record<string, unknown>;
    const message =
      typeof record.msg === "string"
        ? record.msg
        : typeof record.message === "string"
          ? record.message
          : undefined;
    if (message) {
      const location = formatLocation(record.loc);
      return location ? `${location}: ${message}` : message;
    }
    if ("detail" in record) return formatApiErrorDetail(record.detail, fallback);
    try {
      return JSON.stringify(record);
    } catch {
      return fallback;
    }
  }
  return fallback;
}

async function request<T>(
  path: string,
  options?: RequestInit,
  timeoutMs?: number,
): Promise<T> {
  const controller = timeoutMs ? new AbortController() : undefined;
  const timer = controller
    ? window.setTimeout(() => controller.abort(), timeoutMs)
    : undefined;
  try {
    const response = await fetch(`${API}${path}`, {
      ...options,
      signal: controller?.signal ?? options?.signal,
      headers: {
        "Content-Type": "application/json",
        "Accept-Language": i18n.language || "zh-CN",
        ...options?.headers,
      },
    });
    if (!response.ok) {
      let message = response.statusText;
      try {
        const body = await response.json();
        message = formatApiErrorDetail(body.detail ?? body.message ?? body, message);
      } catch {
        // Keep the HTTP status text when the response is not JSON.
      }
      throw new ApiError(message, response.status);
    }
    if (response.status === 204) return undefined as T;
    return response.json() as Promise<T>;
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") {
      throw new ApiError("请求超时，请检查服务状态后重试", 408);
    }
    throw error;
  } finally {
    if (timer !== undefined) window.clearTimeout(timer);
  }
}

export const api = {
  settings: () => request<AppSettings>("/settings"),
  saveSettings: (
    default_projects_root: string,
    command_auto_review_default?: boolean,
  ) =>
    request<AppSettings>("/settings", {
      method: "PUT",
      body: JSON.stringify({
        default_projects_root,
        ...(command_auto_review_default === undefined
          ? {}
          : { command_auto_review_default }),
      }),
    }),
  providers: () => request<Provider[]>("/providers"),
  saveProvider: (
    provider: Partial<Provider> & {
      base_url: string;
      model_name: string;
      api_key?: string;
    },
  ) =>
    request<Provider>(provider.id ? `/providers/${provider.id}` : "/providers", {
      method: provider.id ? "PUT" : "POST",
      body: JSON.stringify({
        name: provider.name ?? "OpenAI Compatible",
        base_url: provider.base_url,
        model_name: provider.model_name,
        api_key: provider.api_key || undefined,
        context_window_tokens: provider.context_window_tokens ?? 128000,
        output_reserve_tokens: provider.output_reserve_tokens ?? 8000,
      }),
    }),
  projects: () => request<Project[]>("/projects"),
  createProject: (payload: {
    name: string;
    goal: string;
    description: string;
    path?: string;
	    kind: "new" | "existing";
	    share_repository_context?: boolean;
	    design_import?: ProjectDesignExport;
	    capabilities?: Array<{
      category: SharedCapability["category"];
      name: string;
      summary?: string;
      provider?: string;
      source?: string;
      status?: SharedCapability["status"];
      implementation_status?: SharedCapability["implementation_status"];
      instructions: Partial<NonNullable<SharedCapability["instructions"]>>;
    }>;
  }) =>
    request<Project>("/projects", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
	  deleteProject: (projectId: string) =>
	    request<void>(`/projects/${projectId}`, { method: "DELETE" }),
	  exportProjectDesign: (projectId: string) =>
	    request<ProjectDesignExport>(`/projects/${projectId}/design-export`),
  projectInitialization: (projectId: string) =>
    request<ProjectInitializationRun>(
      `/projects/${projectId}/initialization`,
    ),
  initializeProject: (projectId: string) =>
    request<ProjectInitializationRun>(
      `/projects/${projectId}/initialize`,
      { method: "POST" },
    ),
  projectActionCatalog: (projectId: string) =>
    request<ProjectActionCatalogItem[]>(
      `/projects/${projectId}/actions/catalog`,
    ),
  interfaceContracts: (projectId: string) =>
    request<InterfaceContractDocument>(
      `/projects/${projectId}/interface-contracts`,
    ),
  rebuildInterfaceContracts: (projectId: string) =>
    request<InterfaceContractDocument>(
      `/projects/${projectId}/interface-contracts/rebuild`,
      { method: "POST" },
    ),
  projectActions: (projectId: string) =>
    request<ProjectActionRun[]>(`/projects/${projectId}/project-actions`),
  actionRequests: (projectId: string) =>
    request<ActionRequest[]>(`/projects/${projectId}/action-requests`),
  retryActionRequest: (actionId: string) =>
    request<ActionRequest>(`/action-requests/${actionId}/retry`, {
      method: "POST",
    }),
  cancelActionRequest: (actionId: string) =>
    request<ActionRequest>(`/action-requests/${actionId}/cancel`, {
      method: "POST",
    }),
  previewProjectAction: (
    projectId: string,
    payload: {
      action_type: string;
      instruction?: string;
      license_type?: string;
    },
  ) =>
    request<ProjectActionRun>(`/projects/${projectId}/actions/preview`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  regenerateProjectAction: (
    runId: string,
    payload: { instruction?: string; excluded_files?: string[] },
  ) =>
    request<ProjectActionRun>(`/project-actions/${runId}/regenerate`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  approveProjectAction: (
    runId: string,
    payload: { excluded_files: string[]; auto_command_review: boolean },
  ) =>
    request<ProjectActionRun>(`/project-actions/${runId}/approve`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  retryProjectAction: (runId: string) =>
    request<ProjectActionRun>(`/project-actions/${runId}/retry`, {
      method: "POST",
    }),
  updateProjectActionAutoReview: (runId: string, enabled: boolean) =>
    request<ProjectActionRun>(
      `/project-actions/${runId}/auto-command-review`,
      {
        method: "PATCH",
        body: JSON.stringify({ enabled }),
      },
    ),
  selectProjectActionSolution: (
    runId: string,
    payload: { option_id?: string; custom_solution?: string },
  ) =>
    request<ActionRequest>(`/project-actions/${runId}/select-solution`, {
      method: "POST",
      body: JSON.stringify(payload),
      headers: {
        "Idempotency-Key": idempotencyKey(`project-solution:${runId}`),
      },
    }),
  approveProjectActionCommand: (approvalId: string) =>
    request<ProjectActionRun>(
      `/project-action-command-approvals/${approvalId}/approve`,
      { method: "POST" },
    ),
  rejectProjectActionCommand: (approvalId: string) =>
    request<ProjectActionRun>(
      `/project-action-command-approvals/${approvalId}/reject`,
      { method: "POST" },
    ),
  reviseProjectActionCommand: (approvalId: string, suggestion: string) =>
    request<ProjectActionRun>(
      `/project-action-command-approvals/${approvalId}/revise`,
      {
        method: "POST",
        body: JSON.stringify({ suggestion }),
      },
    ),
  intake: (projectId: string) =>
    request<Job>(`/projects/${projectId}/intake`, { method: "POST" }),
  latestIntake: (projectId: string) =>
    request<{ brief: Record<string, unknown>; plan: Record<string, unknown> }>(
      `/projects/${projectId}/intake`,
    ),
  scopes: (projectId: string) =>
    request<DesignScope[]>(`/projects/${projectId}/scopes`),
  generateRoot: (projectId: string) =>
    request<DesignScope>(`/projects/${projectId}/scopes/generate`, {
      method: "POST",
    }),
  generateChild: (scopeId: string, source_node_key: string) =>
    request<DesignScope>(`/scopes/${scopeId}/generate`, {
      method: "POST",
      body: JSON.stringify({ source_node_key }),
    }),
  graph: (scopeId: string) => request<ScopeGraph>(`/scopes/${scopeId}`),
  saveGraph: (
    scopeId: string,
    payload: {
      nodes: unknown[];
      edges: unknown[];
      viewport?: unknown;
      reason?: string;
    },
  ) =>
    request<ScopeGraph>(`/scopes/${scopeId}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  approveScope: (scopeId: string, note = "") =>
    request<DesignScope>(`/scopes/${scopeId}/approve`, {
      method: "POST",
      body: JSON.stringify({ note }),
    }),
  redesign: (scopeId: string, instruction: string, apply = false) =>
    request<ArchitecturePreview>(`/scopes/${scopeId}/redesign`, {
      method: "POST",
      body: JSON.stringify({ instruction, apply }),
    }),
  revisions: (scopeId: string) =>
    request<DesignRevision[]>(`/scopes/${scopeId}/revisions`),
  restoreRevision: (scopeId: string, revisionId: string) =>
    request<ScopeGraph>(
      `/scopes/${scopeId}/revisions/${revisionId}/restore`,
      { method: "POST" },
    ),
  previewImplementationBatch: (scopeId: string, instruction = "") =>
    request<ImplementationBatch>(
      `/scopes/${scopeId}/implementation-batches/preview`,
      {
        method: "POST",
        body: JSON.stringify({ instruction }),
      },
    ),
  scopeImplementationBatch: (scopeId: string) =>
    request<ImplementationBatch | null>(
      `/scopes/${scopeId}/implementation-batch`,
    ),
  implementationBatch: (batchId: string) =>
    request<ImplementationBatch>(`/implementation-batches/${batchId}`),
  retryImplementationBatchPreview: (batchId: string, instruction = "") =>
    request<ImplementationBatch>(
      `/implementation-batches/${batchId}/retry-preview`,
      {
        method: "POST",
        body: JSON.stringify({ instruction }),
      },
    ),
  retryImplementationBatchTasks: (batchId: string) =>
    request<ImplementationBatch>(
      `/implementation-batches/${batchId}/retry-tasks`,
      { method: "POST" },
    ),
  approveImplementationBatch: (batchId: string) =>
    request<ImplementationBatch>(
      `/implementation-batches/${batchId}/approve`,
      { method: "POST" },
    ),
  approveImplementationBatchScope: (batchId: string, scopeId: string) =>
    request<ImplementationBatch>(
      `/implementation-batches/${batchId}/scopes/${scopeId}/approve`,
      { method: "POST" },
    ),
  regenerateImplementationBatchScope: (
    batchId: string,
    scopeId: string,
    instruction = "",
  ) =>
    request<ImplementationBatch>(
      `/implementation-batches/${batchId}/scopes/${scopeId}/regenerate`,
      {
        method: "POST",
        body: JSON.stringify({ instruction }),
      },
    ),
  implementationQueue: (projectId?: string) =>
    request<ImplementationRun[]>(
      `/implementations/queue${projectId ? `?project_id=${projectId}` : ""}`,
    ),
  implementationWorkbench: (projectId: string) =>
    request<ImplementationTask[]>(
      `/projects/${projectId}/implementation-workbench`,
    ),
  updateImplementationQueueItem: (
    runId: string,
    payload: { priority?: number; max_attempts?: number },
  ) =>
    request<ImplementationRun>(`/implementations/${runId}/queue`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  updateImplementationAutoReview: (runId: string, enabled: boolean) =>
    request<ImplementationTask>(
      `/implementations/${runId}/auto-command-review`,
      {
        method: "PATCH",
        body: JSON.stringify({ enabled }),
      },
    ),
  retryImplementation: (runId: string) =>
    request<ImplementationRun>(`/implementations/${runId}/retry`, {
      method: "POST",
    }, 15_000),
  completeImplementation: (runId: string) =>
    request<ImplementationRun>(`/implementations/${runId}/complete`, {
      method: "POST",
    }),
  cancelJob: (jobId: string) =>
    request<Job>(`/jobs/${jobId}/cancel`, {
      method: "POST",
    }),
  dismissRun: (runId: string) =>
    request<Job>(`/dismiss/${runId}`, {
      method: "POST",
    }),
  dismissProjectAction: (runId: string) =>
    request<Job>(`/project-actions/${runId}/dismiss`, {
      method: "POST",
    }),
  retryImplementationJob: (jobId: string) =>
    request<ImplementationRun>(`/jobs/${jobId}/retry-implementation`, {
      method: "POST",
    }),
  approveImplementationCommand: (approvalId: string) =>
    request<ImplementationTask>(
      `/implementation-command-approvals/${approvalId}/approve`,
      {
        method: "POST",
      },
    ),
  rejectImplementationCommand: (approvalId: string) =>
    request<ImplementationTask>(
      `/implementation-command-approvals/${approvalId}/reject`,
      {
        method: "POST",
      },
    ),
  reviseImplementationCommand: (approvalId: string, suggestion: string) =>
    request<ImplementationTask>(
      `/implementation-command-approvals/${approvalId}/revise`,
      {
        method: "POST",
        body: JSON.stringify({ suggestion }),
      },
    ),
  selectImplementationRepairSolution: (
    runId: string,
    payload: { option_id?: string; custom_solution?: string },
  ) =>
    request<ActionRequest>(
      `/implementations/${runId}/select-repair-solution`,
      {
        method: "POST",
        body: JSON.stringify(payload),
        headers: {
          "Idempotency-Key": idempotencyKey(`implementation-solution:${runId}`),
        },
      },
    ),
  jobs: (projectId?: string) =>
    request<Job[]>(`/jobs${projectId ? `?project_id=${projectId}` : ""}`),
  technology: (projectId: string) =>
    request<TechnologyRoute>(`/projects/${projectId}/technology`),
  saveTechnology: (
    projectId: string,
    content: { summary: string; items: TechnologyItem[] },
  ) =>
    request<TechnologyRoute>(`/projects/${projectId}/technology`, {
      method: "PUT",
      body: JSON.stringify({ content }),
    }),
  approveTechnology: (projectId: string) =>
    request<TechnologyRoute>(`/projects/${projectId}/technology/approve`, {
      method: "POST",
    }),
  capabilities: (projectId: string) =>
    request<SharedCapability[]>(`/projects/${projectId}/capabilities`),
  capabilityInstructions: (capabilityId: string) =>
    request<SharedCapability>(`/capabilities/${capabilityId}/instructions`),
  createCapability: (
    projectId: string,
    payload: Omit<SharedCapability, "id" | "project_id" | "created_at" | "updated_at">,
  ) =>
    request<SharedCapability>(`/projects/${projectId}/capabilities`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateCapability: (
    capabilityId: string,
    payload: Omit<SharedCapability, "id" | "project_id" | "created_at" | "updated_at">,
  ) =>
    request<SharedCapability>(`/capabilities/${capabilityId}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  deleteCapability: (capabilityId: string) =>
    request<void>(`/capabilities/${capabilityId}`, { method: "DELETE" }),
  pruneCapabilities: (projectId: string) =>
    request<SharedCapability[]>(`/projects/${projectId}/capabilities/prune`, {
      method: "POST",
    }),
  capabilityCandidates: (projectId: string) =>
    request<CapabilityCandidate[]>(`/projects/${projectId}/capability-candidates`),
  acceptCapabilityCandidate: (
    candidateId: string,
    payload?: Omit<SharedCapability, "id" | "project_id" | "created_at" | "updated_at">,
  ) =>
    request<SharedCapability>(`/capability-candidates/${candidateId}/accept`, {
      method: "POST",
      body: payload ? JSON.stringify(payload) : undefined,
    }),
  rejectCapabilityCandidate: (candidateId: string) =>
    request<CapabilityCandidate>(`/capability-candidates/${candidateId}/reject`, {
      method: "POST",
    }),
  changeSets: (projectId: string) =>
    request<ProjectChangeSet[]>(`/projects/${projectId}/change-sets`),
  previewChangeSet: (
    projectId: string,
    payload: {
      scope_id: string;
      nodes?: unknown[];
      edges?: unknown[];
      viewport?: Record<string, unknown>;
      instruction?: string;
      source: "canvas" | "natural_language" | "restore";
    },
  ) =>
    request<ProjectChangeSet>(`/projects/${projectId}/change-sets/preview`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  applyChangeSet: (changeSetId: string) =>
    request<ProjectChangeSet>(`/change-sets/${changeSetId}/apply`, {
      method: "POST",
    }),
  checkoutChangeSet: (projectId: string, changeSetId: string) =>
    request<ProjectChangeSet>(
      `/projects/${projectId}/change-sets/${changeSetId}/checkout`,
      { method: "POST" },
    ),
  changeSetPlanRevisions: (changeSetId: string) =>
    request<ChangeSetPlanRevision[]>(
      `/change-sets/${changeSetId}/implementation-plans`,
    ),
  checkoutChangeSetPlan: (revisionId: string) =>
    request<ImplementationBatch>(
      `/change-set-plan-revisions/${revisionId}/checkout`,
      { method: "POST" },
    ),
  expansions: (projectId: string) =>
    request<DesignExpansion[]>(`/projects/${projectId}/expansions`),
  retryExpansion: (
    runId: string,
    payload: { max_depth?: number; node_limit?: number } = {},
  ) =>
    request<DesignExpansion>(`/expansions/${runId}/retry`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  dismissExpansion: (runId: string) =>
    request<DesignExpansion>(`/expansions/${runId}/dismiss`, {
      method: "POST",
    }),
  dismissPreviewJob: (jobId: string) =>
    request<Job>(`/jobs/${jobId}/dismiss`, {
      method: "POST",
    }),
  repositoryAnalysis: (projectId: string) =>
    request<RepositoryAnalysis | null>(
      `/projects/${projectId}/repository-analysis`,
    ),
  startRepositoryAnalysis: (projectId: string) =>
    request<RepositoryAnalysis>(`/projects/${projectId}/repository-analysis`, {
      method: "POST",
    }),
  retryRepositoryAnalysis: (runId: string, branch_ids: string[] = []) =>
    request<RepositoryAnalysis>(`/repository-analyses/${runId}/retry`, {
      method: "POST",
      body: JSON.stringify({ branch_ids }),
    }),
  resumeRepositoryAnalysis: (runId: string) =>
    request<RepositoryAnalysis>(`/repository-analyses/${runId}/resume`, {
      method: "POST",
    }),
  startupConfigs: (projectId: string) =>
    request<StartupConfig[]>(`/projects/${projectId}/startup-configs`),
  createStartupConfig: (
    projectId: string,
    payload: Pick<StartupConfig, "name" | "command" | "working_directory" | "service_type" | "sort_order">,
  ) =>
    request<StartupConfig>(`/projects/${projectId}/startup-configs`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateStartupConfig: (
    configId: string,
    payload: Pick<StartupConfig, "name" | "command" | "working_directory" | "service_type" | "sort_order">,
  ) =>
    request<StartupConfig>(`/startup-configs/${configId}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  deleteStartupConfig: (configId: string) =>
    request<void>(`/startup-configs/${configId}`, { method: "DELETE" }),
  runtimeSessions: (projectId: string) =>
    request<RuntimeSession[]>(`/projects/${projectId}/runtime-sessions`),
  startRuntime: (configId: string) =>
    request<RuntimeSession>(`/startup-configs/${configId}/start`, { method: "POST" }),
  stopRuntime: (sessionId: string) =>
    request<RuntimeSession>(`/runtime-sessions/${sessionId}/stop`, { method: "POST" }),
  restartRuntime: (sessionId: string) =>
    request<RuntimeSession>(`/runtime-sessions/${sessionId}/restart`, { method: "POST" }),
  logOperation: (payload: {
    project_id?: string;
    kind?: string;
    status?: Job["status"];
    message: string;
    error?: string;
    result?: unknown;
  }) =>
    request<Job>("/jobs/log", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  journey: (projectId: string) =>
    request<ProjectJourney>(`/projects/${projectId}/journey`),
  journeyStart: (projectId: string) =>
    request<ProjectJourney>(`/projects/${projectId}/journey/start`, {
      method: "POST",
    }),
  journeyAdvance: (projectId: string) =>
    request<ProjectJourney>(`/projects/${projectId}/journey/advance`, {
      method: "POST",
    }),
  userDecisions: (projectId: string) =>
    request<UserDecision[]>(`/projects/${projectId}/user-decisions`),
  executionGraph: (projectId: string) =>
    request<ExecutionGraph>(`/projects/${projectId}/execution-graph`),
};
