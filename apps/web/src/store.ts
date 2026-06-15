import { create } from "zustand";

import type { ArchitecturePreview, DesignNode, Job } from "./types";

interface WorkspaceState {
  selectedProjectId?: string;
  selectedScopeId?: string;
  selectedNode?: DesignNode;
  expandedNodeKeys: Set<string>;
  jobs: Job[];
  redesignPreview?: ArchitecturePreview;
  setProject: (id?: string) => void;
  setScope: (id?: string) => void;
  setNode: (node?: DesignNode) => void;
  updateSelectedNode: (patch: Partial<DesignNode>) => void;
  toggleExpanded: (key: string) => void;
  upsertJob: (job: Job) => void;
  setJobs: (jobs: Job[]) => void;
  setRedesignPreview: (preview?: ArchitecturePreview) => void;
}

export const useWorkspaceStore = create<WorkspaceState>((set) => ({
  expandedNodeKeys: new Set(),
  jobs: [],
  setProject: (selectedProjectId) =>
    set({
      selectedProjectId,
      selectedScopeId: undefined,
      selectedNode: undefined,
      expandedNodeKeys: new Set(),
      redesignPreview: undefined,
    }),
  setScope: (selectedScopeId) =>
    set({ selectedScopeId, selectedNode: undefined, redesignPreview: undefined }),
  setNode: (selectedNode) => set({ selectedNode }),
  updateSelectedNode: (patch) =>
    set((state) => ({
      selectedNode: state.selectedNode
        ? { ...state.selectedNode, ...patch }
        : undefined,
    })),
  toggleExpanded: (key) =>
    set((state) => {
      const expandedNodeKeys = new Set(state.expandedNodeKeys);
      if (expandedNodeKeys.has(key)) expandedNodeKeys.delete(key);
      else expandedNodeKeys.add(key);
      return { expandedNodeKeys };
    }),
  upsertJob: (job) =>
    set((state) => ({
      jobs: [job, ...state.jobs.filter((item) => item.id !== job.id)].slice(0, 100),
    })),
  setJobs: (jobs) => set({ jobs }),
  setRedesignPreview: (redesignPreview) => set({ redesignPreview }),
}));
