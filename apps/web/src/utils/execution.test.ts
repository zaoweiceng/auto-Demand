import { describe, expect, it } from "vitest";

import type { ImplementationTask, JobStatus } from "../types";
import {
  isActiveExecutionStatus,
  implementationStageIndex,
  implementationActivityDetail,
  implementationCurrentActivity,
  implementationTaskDetail,
  implementationTaskTitle,
  newestFirst,
  selectCurrentImplementationTask,
  selectImplementationTask,
  visibleImplementationStages,
} from "./execution";

it("excludes completed and cancelled tasks from execution", () => {
  expect(isActiveExecutionStatus("queued")).toBe(true);
  expect(isActiveExecutionStatus("running")).toBe(true);
  expect(isActiveExecutionStatus("interrupted")).toBe(true);
  expect(isActiveExecutionStatus("failed")).toBe(false);
  expect(isActiveExecutionStatus("completed")).toBe(false);
  expect(isActiveExecutionStatus("cancelled")).toBe(false);
});

function task(
  id: string,
  status: JobStatus,
  stage: ImplementationTask["run"]["stage"],
): ImplementationTask {
  return {
    run: {
      id,
      project_id: "project",
      scope_id: "scope",
      status,
      priority: 0,
      attempts: 0,
      max_attempts: 3,
      plan: {
        summary: id,
        files: [],
        validation: {
          mode: "component",
          commands: [],
          test_paths: [],
          owned_paths: [],
          interface_ids: [],
        },
      },
      summary: id,
      stage,
      repair_attempts: 0,
      max_repairs: 3,
      cumulative_repairs: [],
      solution_options: [],
      created_at: "",
      updated_at: "",
    },
    commands: [],
    repairs: [],
    approvals: [],
  };
}

describe("execution helpers", () => {
  it("shows concise current activity with full hover detail", () => {
    const item = task("query", "running", "validating");
    item.run.summary = "查询服务";
    item.run.plan.summary = "实现参数转换、标准化查询条件和查询结果类型";
    item.run.plan.validation = {
      mode: "component",
      commands: [
        {
          command: "go test ./...",
          purpose: "验证当前组件",
          paths: [],
          interface_ids: [],
        },
      ],
      test_paths: [],
      owned_paths: [],
      interface_ids: [],
    };
    item.job = {
      id: "job",
      kind: "implementation",
      status: "running",
      progress: 60,
      message: "正在执行完整验证",
    };

    expect(implementationCurrentActivity(item)).toBe("验证：查询服务");
    expect(implementationActivityDetail(item)).toContain("正在执行完整验证");
    expect(implementationActivityDetail(item)).toContain("go test ./...");
  });

  it("shortens legacy task titles while preserving full detail", () => {
    const item = task("task", "queued", "queued");
    item.run.summary = "这是一个明显超过侧边栏显示范围的历史任务标题，需要被自动缩略显示";
    item.run.plan.summary = "完整实现查询参数转换、条件标准化和结果类型处理";

    expect(implementationTaskTitle(item, 12)).toBe("这是一个明显超过侧边栏…");
    expect(implementationTaskDetail(item)).toBe(
      "完整实现查询参数转换、条件标准化和结果类型处理",
    );
  });

  it("keeps an explicitly selected waiting-approval task visible", () => {
    const running = task("running", "running", "validating");
    const approval = task("approval", "interrupted", "waiting_approval");

    expect(
      selectImplementationTask([running, approval], "approval")?.run.id,
    ).toBe("approval");
  });

  it("sorts mixed queue entries with the newest task first", () => {
    const entries = newestFirst(
      [
        { id: "implementation-old", createdAt: "2026-06-19T08:00:00Z" },
        { id: "expansion-new", createdAt: "2026-06-19T10:00:00Z" },
        { id: "implementation-middle", createdAt: "2026-06-19T09:00:00Z" },
      ],
      (entry) => entry.createdAt,
    );

    expect(entries.map((entry) => entry.id)).toEqual([
      "expansion-new",
      "implementation-middle",
      "implementation-old",
    ]);
  });

  it("prefers an active implementation job", () => {
    expect(
      selectCurrentImplementationTask([
        task("done", "completed", "completed"),
        task("running", "running", "validating"),
      ])?.run.id,
    ).toBe("running");
  });

  it("maps explicit stages", () => {
    expect(implementationStageIndex(task("queued", "queued", "queued"))).toBe(0);
    expect(implementationStageIndex(task("repair", "running", "repairing"))).toBe(4);
    expect(
      implementationStageIndex(task("approval", "interrupted", "waiting_approval")),
    ).toBe(5);
    expect(implementationStageIndex(task("done", "completed", "completed"))).toBe(5);
  });

  it("shows the actual failed phase instead of completion", () => {
    const failed = task("failed", "failed", "failed");
    failed.job = {
      id: "job",
      kind: "implementation",
      status: "failed",
      progress: 60,
      message: "failed",
    };
    expect(implementationStageIndex(failed)).toBe(3);
  });

  it("only shows optional stages after they become relevant", () => {
    const normal = task("normal", "running", "validating");
    expect(visibleImplementationStages(normal)).toEqual([
      "queued",
      "preparing",
      "writing",
      "validating",
      "integrating",
      "completed",
    ]);

    const repairing = task("repair", "running", "repairing");
    repairing.run.repair_attempts = 1;
    expect(visibleImplementationStages(repairing)).toContain("repairing");
    expect(visibleImplementationStages(repairing)).not.toContain("waiting_solution");

    const solution = task("solution", "interrupted", "waiting_solution");
    solution.run.solution_options = [
      {
        id: "option",
        title: "方案",
        description: "描述",
        rationale: "原因",
        tradeoffs: [],
      },
    ];
    expect(visibleImplementationStages(solution)).toContain("waiting_solution");

    const planning = task("planning", "interrupted", "solution_planning");
    expect(visibleImplementationStages(planning)).toContain("solution_planning");
    expect(implementationCurrentActivity(planning)).toContain("生成修复计划");
  });
});
