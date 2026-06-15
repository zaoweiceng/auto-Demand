import { useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";

import { useWorkspaceStore } from "../store";
import type { Job } from "../types";

export function useEventStream() {
  const queryClient = useQueryClient();
  const upsertJob = useWorkspaceStore((state) => state.upsertJob);

  useEffect(() => {
    const protocol = window.location.protocol === "https:" ? "wss" : "ws";
    const socket = new WebSocket(
      `${protocol}://${window.location.host}/api/v1/events`,
    );
    socket.onmessage = (message) => {
      const event = JSON.parse(message.data) as { type: string; job?: Job };
      if (event.type === "job.updated" && event.job) {
        upsertJob(event.job);
        void queryClient.invalidateQueries({ queryKey: ["jobs"] });
        if (event.job.status === "completed") {
          void queryClient.invalidateQueries({ queryKey: ["graph"] });
          void queryClient.invalidateQueries({ queryKey: ["scopes"] });
        }
      }
    };
    return () => socket.close();
  }, [queryClient, upsertJob]);
}

