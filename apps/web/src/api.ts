import type {
  AppSettings,
  ArchitecturePreview,
  DesignRevision,
  DesignScope,
  ImplementationRun,
  Job,
  Project,
  Provider,
  ScopeGraph,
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

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  const response = await fetch(`${API}${path}`, {
    ...options,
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
  previewImplementation: (scope_id: string) =>
    request<ImplementationRun>("/implementations/preview", {
      method: "POST",
      body: JSON.stringify({ scope_id }),
    }),
  approveImplementation: (run_id: string) =>
    request<ImplementationRun>("/implementations/approve", {
      method: "POST",
      body: JSON.stringify({ run_id }),
    }),
  jobs: (projectId?: string) =>
    request<Job[]>(`/jobs${projectId ? `?project_id=${projectId}` : ""}`),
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
