import { beforeEach, describe, expect, it } from "vitest";

import { useWorkspaceStore } from "./store";

describe("uiDetailMode global state", () => {
  beforeEach(() => {
    window.localStorage.clear();
    useWorkspaceStore.setState({ uiDetailMode: "standard" });
  });

  it("defaults to standard mode", () => {
    expect(useWorkspaceStore.getState().uiDetailMode).toBe("standard");
  });

  it("switches mode and persists to localStorage", () => {
    useWorkspaceStore.getState().setUiDetailMode("advanced");
    expect(useWorkspaceStore.getState().uiDetailMode).toBe("advanced");
    expect(window.localStorage.getItem("autodemand.uiDetailMode")).toBe("advanced");

    useWorkspaceStore.getState().setUiDetailMode("novice");
    expect(useWorkspaceStore.getState().uiDetailMode).toBe("novice");
    expect(window.localStorage.getItem("autodemand.uiDetailMode")).toBe("novice");
  });
});
