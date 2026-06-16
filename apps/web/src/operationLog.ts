import { api } from "./api";
import { useWorkspaceStore } from "./store";
import type { Job, JobStatus } from "./types";

interface OperationLogInput {
  message: string;
  kind?: string;
  projectId?: string | null;
  status?: JobStatus;
  error?: string;
  result?: unknown;
}

export function recordOperation({
  message,
  kind = "operation",
  projectId,
  status = "completed",
  error,
  result,
}: OperationLogInput): void {
  const state = useWorkspaceStore.getState();
  const resolvedProjectId = projectId === null ? undefined : projectId ?? state.selectedProjectId;
  const localJob: Job = {
    id: `local-${Date.now()}-${Math.random().toString(16).slice(2)}`,
    project_id: resolvedProjectId,
    kind,
    status,
    progress: status === "completed" ? 100 : 0,
    message,
    error,
    result,
    created_at: new Date().toISOString(),
    updated_at: new Date().toISOString(),
  };
  state.upsertJob(localJob);
  void api
    .logOperation({
      project_id: resolvedProjectId,
      kind,
      status,
      message,
      error,
      result,
    })
    .then((job) => useWorkspaceStore.getState().upsertJob(job))
    .catch(() => {
      // Keep the local entry; operation logging must not block the operation itself.
    });
}
