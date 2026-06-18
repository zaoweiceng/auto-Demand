import { describe, expect, it } from "vitest";

import type { Job } from "../types";
import { implementationStageIndex, selectCurrentImplementationJob } from "./execution";

function job(id: string, status: Job["status"], progress: number): Job {
  return {
    id,
    kind: "implementation",
    status,
    progress,
    message: id,
  };
}

describe("execution helpers", () => {
  it("prefers an active implementation job", () => {
    expect(
      selectCurrentImplementationJob([
        job("done", "completed", 100),
        job("running", "running", 45),
      ])?.id,
    ).toBe("running");
  });

  it("maps progress to compact execution stages", () => {
    expect(implementationStageIndex(job("queued", "queued", 0))).toBe(0);
    expect(implementationStageIndex(job("prepared", "running", 5))).toBe(1);
    expect(implementationStageIndex(job("validating", "running", 45))).toBe(2);
    expect(implementationStageIndex(job("done", "completed", 100))).toBe(3);
  });
});
