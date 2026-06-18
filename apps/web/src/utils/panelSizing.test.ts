import { describe, expect, it } from "vitest";

import { clampPanelSize } from "./panelSizing";

describe("panel sizing", () => {
  it("keeps each panel inside its usable range", () => {
    expect(clampPanelSize("sidebar", 100)).toBe(190);
    expect(clampPanelSize("sidebar", 300)).toBe(300);
    expect(clampPanelSize("inspector", 900)).toBe(560);
    expect(clampPanelSize("bottom", 80)).toBe(160);
  });
});
