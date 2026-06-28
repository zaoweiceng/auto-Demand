import type { DesignStatus, JobStatus, NodeKind } from "./types";

export const designStatusLabels: Record<DesignStatus, string> = {
  draft: "草稿",
  awaiting_approval: "待确认",
  approved: "已确认",
  stale: "待重新设计",
  implementing: "实现中",
  implemented: "已实现",
  failed: "失败",
};

export const jobStatusLabels: Record<JobStatus, string> = {
  queued: "等待中",
  running: "进行中",
  completed: "已完成",
  failed: "失败",
  cancelled: "已取消",
  interrupted: "已中断",
};

export const jobKindLabels: Record<string, string> = {
  intake: "需求细化",
  implementation: "组件实现",
  implementation_preview: "递归实现计划",
  design: "架构设计",
  operation: "操作记录",
};

const taskMessageLabels: Record<string, string> = {
  "Refining project requirements": "正在细化项目需求",
  "Project brief and plan generated": "项目简报与实施计划已生成",
  "Project intake failed": "项目需求细化失败",
  "Preparing project workspace": "正在准备项目工作区",
  "Files written; running validation": "文件已写入，正在执行验证",
  "Implementation completed": "组件实现与验证已完成",
  "Implementation failed": "组件实现失败",
  "Implementation cancelled": "实现任务已取消",
  "Interrupted by application restart": "应用重启导致任务中断",
  "Cancelled by user": "用户已取消任务",
};

export function localizeTaskMessage(message: string, kind: string): string {
  return (
    (taskMessageLabels[message] ?? message) ||
    jobKindLabels[kind] ||
    "后台任务"
  );
}

export const nodeKindLabels: Record<NodeKind, string> = {
  system: "系统",
  service: "服务",
  component: "组件",
  interface: "接口",
  data: "数据模型",
  storage: "存储",
  external: "外部依赖",
  function: "函数",
  type: "类型",
  variable: "变量",
};

export type ArchitectureLayer =
  | "client"
  | "gateway"
  | "backend"
  | "data"
  | "external";

export type ArchitectureRole = "layer" | "module";

export const architectureLayerLabels: Record<ArchitectureLayer, string> = {
  client: "客户端 / 前端",
  gateway: "接口边界",
  backend: "服务端",
  data: "数据层",
  external: "外部依赖",
};

export const architectureRoleLabels: Record<ArchitectureRole, string> = {
  layer: "架构层",
  module: "组件 / 功能模块",
};

export function localizeRevisionReason(reason: string): string {
  if (reason === "generated") return "模型生成";
  if (reason === "canvas edit") return "画布编辑";
  if (reason === "manual edit") return "人工编辑";
  if (reason.startsWith("before: ")) return `修改前：${reason.slice(8)}`;
  if (reason.startsWith("AI redesign: ")) return `AI 重设计：${reason.slice(13)}`;
  if (reason.startsWith("restore revision ")) {
    return `恢复版本 ${reason.slice(17)}`;
  }
  return reason;
}

export function localizeFileAction(action: string): string {
  return { create: "新建", update: "修改" }[action] ?? action;
}
