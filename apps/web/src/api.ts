import type {
  AppSettings,
  ArchitecturePreview,
  DesignRevision,
  DesignScope,
  DesignExpansion,
  ImplementationRun,
  ImplementationBatch,
  ImplementationTask,
  Job,
  Project,
  ProjectActionCatalogItem,
  ProjectActionRun,
  ProjectInitializationRun,
  Provider,
  RepositoryAnalysis,
  ScopeGraph,
  RuntimeSession,
  SharedResource,
  StartupConfig,
  TechnologyRoute,
  TechnologyItem,
} from "./types";
import i18n from "./i18n";

const API = "/api/v1";

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
  }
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
        message = body.detail ?? message;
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
  saveSettings: (default_projects_root: string) =>
    request<AppSettings>("/settings", {
      method: "PUT",
      body: JSON.stringify({ default_projects_root }),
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
  }) =>
    request<Project>("/projects", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  deleteProject: (projectId: string) =>
    request<void>(`/projects/${projectId}`, { method: "DELETE" }),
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
  projectActions: (projectId: string) =>
    request<ProjectActionRun[]>(`/projects/${projectId}/project-actions`),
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
  approveImplementationBatch: (batchId: string) =>
    request<ImplementationBatch>(
      `/implementation-batches/${batchId}/approve`,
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
    request<ImplementationTask>(
      `/implementations/${runId}/select-repair-solution`,
      {
        method: "POST",
        body: JSON.stringify(payload),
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
  sharedResources: (projectId: string) =>
    request<SharedResource[]>(`/projects/${projectId}/shared`),
  createSharedResource: (
    projectId: string,
    payload: Omit<SharedResource, "id" | "project_id" | "created_at" | "updated_at">,
  ) =>
    request<SharedResource>(`/projects/${projectId}/shared`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateSharedResource: (
    resourceId: string,
    payload: Omit<SharedResource, "id" | "project_id" | "created_at" | "updated_at">,
  ) =>
    request<SharedResource>(`/shared/${resourceId}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  deleteSharedResource: (resourceId: string) =>
    request<void>(`/shared/${resourceId}`, { method: "DELETE" }),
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
};
