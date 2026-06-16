import { beforeEach, describe, expect, it } from "vitest";

import { useWorkspaceStore } from "./store";
import type { DesignNode } from "./types";

const node: DesignNode = {
  id: "node-id",
  scope_id: "scope-id",
  node_key: "api",
  kind: "service",
  label: "API",
  description: "Initial",
  details: {},
  position: { x: 0, y: 0 },
  has_children: true,
};

describe("workspace store", () => {
  beforeEach(() => {
    useWorkspaceStore.setState({
      selectedProjectId: undefined,
      selectedScopeId: undefined,
      selectedNode: undefined,
      expandedNodeKeys: new Set(),
      jobs: [],
      redesignPreview: undefined,
    });
  });

  it("resets nested selection when switching projects", () => {
    useWorkspaceStore.getState().setScope("scope-id");
    useWorkspaceStore.getState().setNode(node);
    useWorkspaceStore.getState().setProject("project-id");

    const state = useWorkspaceStore.getState();
    expect(state.selectedProjectId).toBe("project-id");
    expect(state.selectedScopeId).toBeUndefined();
    expect(state.selectedNode).toBeUndefined();
  });

  it("updates a selected design node without losing identity", () => {
    useWorkspaceStore.getState().setNode(node);
    useWorkspaceStore.getState().updateSelectedNode({ label: "Public API" });

    expect(useWorkspaceStore.getState().selectedNode).toMatchObject({
      id: "node-id",
      label: "Public API",
      description: "Initial",
    });
  });

  it("toggles inline expansion and keeps jobs unique", () => {
    useWorkspaceStore.getState().toggleExpanded("node-id");
    expect(useWorkspaceStore.getState().expandedNodeKeys.has("node-id")).toBe(true);
    useWorkspaceStore.getState().toggleExpanded("node-id");
    expect(useWorkspaceStore.getState().expandedNodeKeys.has("node-id")).toBe(false);

    useWorkspaceStore.getState().upsertJob({
      id: "job",
      kind: "design",
      status: "running",
      progress: 20,
      message: "Running",
    });
    useWorkspaceStore.getState().upsertJob({
      id: "job",
      kind: "design",
      status: "completed",
      progress: 100,
      message: "Done",
    });
    expect(useWorkspaceStore.getState().jobs).toHaveLength(1);
    expect(useWorkspaceStore.getState().jobs[0].status).toBe("completed");
  });

  it("keeps operation records in the task list", () => {
    useWorkspaceStore.getState().upsertJob({
      id: "operation",
      project_id: "project-id",
      kind: "operation",
      status: "completed",
      progress: 100,
      message: "画布设计已保存",
    });

    expect(useWorkspaceStore.getState().jobs[0]).toMatchObject({
      kind: "operation",
      message: "画布设计已保存",
    });
  });
});
