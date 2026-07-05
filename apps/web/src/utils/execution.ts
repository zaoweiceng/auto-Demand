import type {
  ImplementationStage,
  ImplementationTask,
} from "../types";

export function isActiveExecutionStatus(status: string): boolean {
  return ["queued", "running", "interrupted"].includes(status);
}

export type VisibleImplementationStage = Exclude<ImplementationStage, "failed">;

export function implementationTaskTitle(
  task: ImplementationTask,
  maxLength = 32,
): string {
  const title =
    task.run.summary ||
    task.run.plan.title ||
    task.run.plan.summary ||
    "组件实现任务";
  return title.length > maxLength
    ? `${title.slice(0, maxLength - 1).trimEnd()}…`
    : title;
}

export function implementationTaskDetail(task: ImplementationTask): string {
  return task.run.plan.summary || task.run.summary || "组件实现任务";
}

const implementationActivityLabels: Record<ImplementationStage, string> = {
  queued: "等待执行",
  preparing: "准备",
  writing: "写入",
  validating: "验证",
  repairing: "自动修复",
  solution_planning: "生成修复计划",
  waiting_solution: "等待修复方案",
  waiting_approval: "等待命令审批",
  waiting_project_action: "等待升级任务",
  integrating: "集成",
  completed: "完成",
  failed: "执行失败",
};

export function implementationCurrentActivity(
  task: ImplementationTask,
): string {
  const stage = implementationActivityLabels[task.run.stage];
  const title = implementationTaskTitle(task, 24);
  const repair =
    task.run.stage === "repairing"
      ? ` · 已完成 ${task.run.repair_attempts} 次有效修复`
      : "";
  return `${stage}${repair}：${title}`;
}

export function implementationActivityDetail(
  task: ImplementationTask,
): string {
  const failure = task.run.last_failure;
  const command =
    typeof failure?.failed_command === "string"
      ? failure.failed_command
      : task.run.plan.validation?.commands[0]?.command;
  return [
    task.job?.message,
    implementationTaskDetail(task),
    command ? `当前命令：${command}` : undefined,
  ]
    .filter(Boolean)
    .join("\n");
}

export function newestFirst<T>(
  items: T[],
  createdAt: (item: T) => string,
): T[] {
  return [...items].sort(
    (left, right) =>
      new Date(createdAt(right)).getTime() -
      new Date(createdAt(left)).getTime(),
  );
}

export function selectCurrentImplementationTask(
  tasks: ImplementationTask[],
): ImplementationTask | undefined {
  return (
    tasks.find((task) => task.run.status === "running") ??
    tasks.find((task) => task.run.stage === "solution_planning") ??
    tasks.find((task) => task.run.stage === "waiting_solution") ??
    tasks.find((task) => task.run.stage === "waiting_approval") ??
    tasks.find((task) => task.run.stage === "waiting_project_action") ??
    tasks.find((task) => task.run.status === "queued") ??
    tasks[0]
  );
}

export function selectImplementationTask(
  tasks: ImplementationTask[],
  selectedRunId?: string,
): ImplementationTask | undefined {
  return (
    tasks.find((task) => task.run.id === selectedRunId) ??
    selectCurrentImplementationTask(tasks)
  );
}

export function visibleImplementationStages(
  task?: ImplementationTask,
): VisibleImplementationStage[] {
  const stages: VisibleImplementationStage[] = [
    "queued",
    "preparing",
    "writing",
    "validating",
  ];
  if (
    task &&
    (task.run.repair_attempts > 0 ||
      task.run.cumulative_repairs.length > 0 ||
      task.run.stage === "repairing" ||
      task.run.stage === "solution_planning" ||
      task.run.stage === "waiting_solution" ||
      task.run.stage === "waiting_approval" ||
      (task.run.stage === "failed" && (task.job?.progress ?? 0) >= 70))
  ) {
    stages.push("repairing");
  }
  if (task?.run.stage === "solution_planning") {
    stages.push("solution_planning");
  }
  if (
    task &&
    (task.run.stage === "waiting_solution" ||
      task.run.solution_options.length > 0 ||
      Boolean(task.run.selected_solution))
  ) {
    stages.push("waiting_solution");
  }
  if (
    task &&
    (task.run.stage === "waiting_approval" || task.approvals.length > 0)
  ) {
    stages.push("waiting_approval");
  }
  if (task?.run.stage === "waiting_project_action") {
    stages.push("waiting_project_action");
  }
  stages.push("integrating", "completed");
  return stages;
}

function effectiveStage(task: ImplementationTask): VisibleImplementationStage {
  if (task.run.stage !== "failed") return task.run.stage;
  const progress = task.job?.progress ?? 0;
  if (progress >= 90) return "integrating";
  if (progress >= 70) return "repairing";
  if (progress >= 60) return "validating";
  if (progress >= 40) return "writing";
  if (progress >= 5) return "preparing";
  return "queued";
}

export function implementationStageIndex(
  task?: ImplementationTask,
  stages = visibleImplementationStages(task),
): number {
  if (!task) return 0;
  const index = stages.indexOf(effectiveStage(task));
  return index >= 0 ? index : 0;
}
