import { useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";

import { useWorkspaceStore } from "../store";
import type { Job, RuntimeSession } from "../types";

export function useEventStream() {
  const queryClient = useQueryClient();
  const upsertJob = useWorkspaceStore((state) => state.upsertJob);

  useEffect(() => {
    const protocol = window.location.protocol === "https:" ? "wss" : "ws";
    const socket = new WebSocket(
      `${protocol}://${window.location.host}/api/v1/events`,
    );
    socket.onmessage = (message) => {
      const event = JSON.parse(message.data) as {
        type: string;
        job?: Job;
        session?: RuntimeSession;
        session_id?: string;
        project_id?: string;
        output?: string;
      };
      if (event.type === "job.updated" && event.job) {
        upsertJob(event.job);
        void queryClient.invalidateQueries({ queryKey: ["jobs"] });
        if (event.job.status === "completed") {
          void queryClient.invalidateQueries({ queryKey: ["graph"] });
          void queryClient.invalidateQueries({ queryKey: ["scopes"] });
        }
      }
      if (event.type === "runtime.session.updated" && event.session) {
        queryClient.setQueryData<RuntimeSession[]>(
          ["runtimeSessions", event.session.project_id],
          (current = []) => [
            event.session!,
            ...current.filter((item) => item.id !== event.session!.id),
          ],
        );
      }
      if (
        event.type === "runtime.output" &&
        event.session_id &&
        event.project_id &&
        event.output
      ) {
        queryClient.setQueryData<RuntimeSession[]>(
          ["runtimeSessions", event.project_id],
          (current = []) =>
            current.map((item) =>
              item.id === event.session_id
                ? { ...item, log_text: `${item.log_text}${event.output}`.slice(-100_000) }
                : item,
            ),
        );
      }
      if (event.type === "design.expansion.updated") {
        void queryClient.invalidateQueries({ queryKey: ["expansions"] });
        void queryClient.invalidateQueries({ queryKey: ["scopes"] });
      }
      if (event.type === "implementation.workbench.updated") {
        void queryClient.invalidateQueries({
          queryKey: ["implementationWorkbench", event.project_id],
        });
        void queryClient.invalidateQueries({ queryKey: ["implementationBatch"] });
        void queryClient.invalidateQueries({ queryKey: ["jobs", event.project_id] });
      }
      if (event.type === "project-actions.updated") {
        void queryClient.invalidateQueries({
          queryKey: ["projectActions", event.project_id],
        });
        void queryClient.invalidateQueries({
          queryKey: ["projectActionCatalog", event.project_id],
        });
        void queryClient.invalidateQueries({
          queryKey: ["jobs", event.project_id],
        });
      }
      if (event.type === "action-request.updated") {
        void queryClient.invalidateQueries({
          queryKey: ["actionRequests", event.project_id],
        });
        void queryClient.invalidateQueries({
          queryKey: ["implementationWorkbench", event.project_id],
        });
        void queryClient.invalidateQueries({
          queryKey: ["projectActions", event.project_id],
        });
        void queryClient.invalidateQueries({
          queryKey: ["jobs", event.project_id],
        });
      }
      if (event.type === "repository.analysis.updated") {
        void queryClient.invalidateQueries({ queryKey: ["repositoryAnalysis"] });
        void queryClient.invalidateQueries({ queryKey: ["projects"] });
        void queryClient.invalidateQueries({ queryKey: ["scopes"] });
        void queryClient.invalidateQueries({ queryKey: ["graph"] });
        void queryClient.invalidateQueries({ queryKey: ["technology"] });
        void queryClient.invalidateQueries({ queryKey: ["capabilities"] });
        void queryClient.invalidateQueries({ queryKey: ["capabilityCandidates"] });
      }
    };
    return () => socket.close();
  }, [queryClient, upsertJob]);
}
