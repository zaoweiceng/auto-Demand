import {
  ApartmentOutlined,
  BellOutlined,
  CheckCircleFilled,
  CodeOutlined,
  DeploymentUnitOutlined,
  MenuFoldOutlined,
  MenuUnfoldOutlined,
  OrderedListOutlined,
  PlayCircleOutlined,
  ProfileOutlined,
} from "@ant-design/icons";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  App as AntApp,
  Badge,
  Button,
  Drawer,
  Segmented,
  Tooltip,
} from "antd";
import {
  useEffect,
  useMemo,
  useState,
  type CSSProperties,
  type PointerEvent as ReactPointerEvent,
  type ReactNode,
} from "react";

import { api } from "./api";
import { ArchitectureWorkspaceView } from "./components/ArchitectureWorkspaceView";
import { ContextPanel } from "./components/ContextPanel";
import { DecisionInbox } from "./components/DecisionInbox";
import { ExecutionDagView } from "./components/ExecutionDagView";
import { ExecutionNodeDrawer } from "./components/ExecutionNodeDrawer";
import { ExecutionPanel } from "./components/ExecutionPanel";
import { InspectorPanel } from "./components/InspectorPanel";
import { JourneyBar } from "./components/JourneyBar";
import { NewProjectModal } from "./components/NewProjectModal";
import { ProjectSidebar } from "./components/ProjectSidebar";
import { QueuePanel } from "./components/QueuePanel";
import {
  ReviewDetailPanel,
  type ReviewDetailTarget,
} from "./components/ReviewDetailPanel";
import { RuntimePanel } from "./components/RuntimePanel";
import { SettingsModal } from "./components/SettingsModal";
import { TaskLog } from "./components/TaskLog";
import { useEventStream } from "./hooks/useEventStream";
import { recordOperation } from "./operationLog";
import { useWorkspaceStore } from "./store";
import type { UiDetailMode, UserDecision } from "./types";
import {
  clampPanelSize,
  loadPanelSize,
  savePanelSize,
  type PanelSizeKey,
} from "./utils/panelSizing";

type CenterView = "architecture" | "execution" | "context";

const CENTER_VIEW_OPTIONS: Array<{ label: string; value: CenterView; icon: ReactNode }> = [
  { label: "架构", value: "architecture", icon: <ApartmentOutlined /> },
  { label: "执行", value: "execution", icon: <DeploymentUnitOutlined /> },
  { label: "上下文", value: "context", icon: <ProfileOutlined /> },
];

const UI_DETAIL_MODE_OPTIONS: Array<{ label: string; value: UiDetailMode }> = [
  { label: "新手", value: "novice" },
  { label: "标准", value: "standard" },
  { label: "高级", value: "advanced" },
];

// detail_ref 为 Record<string, unknown>，安全读取字符串字段。
function refString(
  detail: Record<string, unknown>,
  key: string,
): string | undefined {
  const value = detail[key];
  return typeof value === "string" ? value : undefined;
}

type WorkspaceStyle = CSSProperties & Record<`--${string}`, string>;

export default function App() {
  useEventStream();
  const { message } = AntApp.useApp();
  const queryClient = useQueryClient();
  const [projectModalOpen, setProjectModalOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [activeBottomTab, setActiveBottomTab] = useState<
    "execution" | "queue" | "tasks" | "runtime"
  >();
  const [centerView, setCenterView] = useState<CenterView>("architecture");
  const [detailTarget, setDetailTarget] = useState<ReviewDetailTarget>({
    kind: "none",
  });
  const [executionDrawerOpen, setExecutionDrawerOpen] = useState(false);
  const [decisionsDrawerOpen, setDecisionsDrawerOpen] = useState(false);
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [sidebarWidth, setSidebarWidth] = useState(() => loadPanelSize("sidebar"));
  const [inspectorWidth, setInspectorWidth] = useState(() =>
    loadPanelSize("inspector"),
  );
  const [bottomHeight, setBottomHeight] = useState(() => loadPanelSize("bottom"));
  const selectedProjectId = useWorkspaceStore((state) => state.selectedProjectId);
  const selectedScopeId = useWorkspaceStore((state) => state.selectedScopeId);
  const jobs = useWorkspaceStore((state) => state.jobs);
  const setProject = useWorkspaceStore((state) => state.setProject);
  const setScope = useWorkspaceStore((state) => state.setScope);
  const setJobs = useWorkspaceStore((state) => state.setJobs);
  const uiDetailMode = useWorkspaceStore((state) => state.uiDetailMode);
  const setUiDetailMode = useWorkspaceStore((state) => state.setUiDetailMode);

  const settingsQuery = useQuery({
    queryKey: ["settings"],
    queryFn: api.settings,
  });
  const providersQuery = useQuery({
    queryKey: ["providers"],
    queryFn: api.providers,
  });
  const projectsQuery = useQuery({
    queryKey: ["projects"],
    queryFn: api.projects,
  });
  const scopesQuery = useQuery({
    queryKey: ["scopes", selectedProjectId],
    queryFn: () => api.scopes(selectedProjectId!),
    enabled: Boolean(selectedProjectId),
  });
  const repositoryAnalysisQuery = useQuery({
    queryKey: ["repositoryAnalysis", selectedProjectId],
    queryFn: () => api.repositoryAnalysis(selectedProjectId!),
    enabled: Boolean(selectedProjectId),
    refetchInterval: 3_000,
  });
  const jobsQuery = useQuery({
    queryKey: ["jobs", selectedProjectId],
    queryFn: () => api.jobs(selectedProjectId),
    refetchInterval: 5_000,
  });
  const workbenchQuery = useQuery({
    queryKey: ["implementationWorkbench", selectedProjectId],
    queryFn: () => api.implementationWorkbench(selectedProjectId!),
    enabled: Boolean(selectedProjectId),
    refetchInterval: 5_000,
  });
  const expansionsQuery = useQuery({
    queryKey: ["expansions", selectedProjectId],
    queryFn: () => api.expansions(selectedProjectId!),
    enabled: Boolean(selectedProjectId),
    refetchInterval: 5_000,
  });
  const projectActionsQuery = useQuery({
    queryKey: ["projectActions", selectedProjectId],
    queryFn: () => api.projectActions(selectedProjectId!),
    enabled: Boolean(selectedProjectId),
    refetchInterval: 5_000,
  });
  const actionRequestsQuery = useQuery({
    queryKey: ["actionRequests", selectedProjectId],
    queryFn: () => api.actionRequests(selectedProjectId!),
    enabled: Boolean(selectedProjectId),
    refetchInterval: 2_000,
  });
  const journeyQuery = useQuery({
    queryKey: ["journey", selectedProjectId],
    queryFn: () => api.journey(selectedProjectId!),
    enabled: Boolean(selectedProjectId),
    refetchInterval: 4_000,
  });
  const userDecisionsQuery = useQuery({
    queryKey: ["userDecisions", selectedProjectId],
    queryFn: () => api.userDecisions(selectedProjectId!),
    enabled: Boolean(selectedProjectId),
    refetchInterval: 4_000,
  });
  const executionGraphQuery = useQuery({
    queryKey: ["executionGraph", selectedProjectId],
    queryFn: () => api.executionGraph(selectedProjectId!),
    enabled: Boolean(selectedProjectId),
    refetchInterval: 4_000,
  });

  useEffect(() => {
    if (!selectedProjectId && projectsQuery.data?.length) {
      setProject(projectsQuery.data[0].id);
    }
  }, [projectsQuery.data, selectedProjectId, setProject]);

  useEffect(() => {
    if (!selectedScopeId && scopesQuery.data?.length) {
      const root =
        scopesQuery.data.find((scope) => !scope.parent_scope_id) ??
        scopesQuery.data[0];
      setScope(root.id);
    }
  }, [scopesQuery.data, selectedScopeId, setScope]);

  useEffect(() => {
    if (jobsQuery.data) setJobs(jobsQuery.data);
  }, [jobsQuery.data, setJobs]);

  useEffect(() => {
    if (
      jobs.some(
        (job) =>
          (job.kind === "implementation" ||
            job.kind === "implementation_preview") &&
          (job.status === "running" || job.status === "queued"),
      )
    ) {
      setActiveBottomTab("execution");
    }
  }, [jobs]);

  useEffect(() => {
    if (
      actionRequestsQuery.data?.some((action) =>
        ["queued", "running"].includes(action.status),
      )
    ) {
      setActiveBottomTab("execution");
    }
  }, [actionRequestsQuery.data]);

  const projects = projectsQuery.data ?? [];
  const scopes = scopesQuery.data ?? [];
  const project = projects.find((item) => item.id === selectedProjectId);
  const scope = scopes.find((item) => item.id === selectedScopeId);
  const provider = providersQuery.data?.find((item) => item.is_active);
  const userDecisions = useMemo(
    () => userDecisionsQuery.data ?? [],
    [userDecisionsQuery.data],
  );
  const pendingDecisionCount = userDecisions.length;
  const implementationTasks = workbenchQuery.data ?? [];
  const expansionTasks = expansionsQuery.data ?? [];
  const projectActionTasks = projectActionsQuery.data ?? [];
  const implementationPreviewJobs = jobs.filter(
    (job) => job.kind === "implementation_preview",
  );
  // 是否存在仍在进行中的实现计划预览任务（用于把「生成实现计划」按钮置为进行中，
  // 避免用户在后台任务未完成时重复点击）。
  const hasActivePreviewJob = implementationPreviewJobs.some(
    (job) => job.status === "queued" || job.status === "running",
  );
  const actionRequests = useMemo(
    () => actionRequestsQuery.data ?? [],
    [actionRequestsQuery.data],
  );
  const runningCount = useMemo(
    () =>
      jobs.filter(
        (job) => job.status === "running" || job.status === "queued",
      ).length +
      actionRequests.filter((action) =>
        ["queued", "running"].includes(action.status),
      ).length,
    [actionRequests, jobs],
  );
  const queueCount =
    implementationTasks.length +
    expansionTasks.length +
    projectActionTasks.length +
    implementationPreviewJobs.length;
  const bottomOpen = Boolean(activeBottomTab);
  const invalidateExecutionState = () => {
    void queryClient.invalidateQueries({ queryKey: ["jobs", selectedProjectId] });
    void queryClient.invalidateQueries({ queryKey: ["implementationBatch"] });
    void queryClient.invalidateQueries({
      queryKey: ["implementationWorkbench", selectedProjectId],
    });
    void queryClient.invalidateQueries({
      queryKey: ["expansions", selectedProjectId],
    });
    void queryClient.invalidateQueries({
      queryKey: ["projectActions", selectedProjectId],
    });
    void queryClient.invalidateQueries({
      queryKey: ["actionRequests", selectedProjectId],
    });
    void queryClient.invalidateQueries({ queryKey: ["scopes", selectedProjectId] });
    void queryClient.invalidateQueries({ queryKey: ["journey", selectedProjectId] });
    void queryClient.invalidateQueries({
      queryKey: ["userDecisions", selectedProjectId],
    });
    void queryClient.invalidateQueries({
      queryKey: ["executionGraph", selectedProjectId],
    });
  };
  const retryPreviewJobMutation = useMutation({
    mutationFn: (batchId: string) => api.retryImplementationBatchPreview(batchId),
    onSuccess: () => {
      setActiveBottomTab("queue");
      invalidateExecutionState();
      message.success("已继续生成递归实现计划，将跳过已完成的层级");
    },
    onError: (error) => {
      invalidateExecutionState();
      message.error(`重试失败：${error.message}`);
    },
  });
  // 从待办中心 / 旅程直接提交递归实现批次进入执行队列。
  const approveBatchMutation = useMutation({
    mutationFn: (batchId: string) => api.approveImplementationBatch(batchId),
    onSuccess: () => {
      setActiveBottomTab("execution");
      invalidateExecutionState();
      message.success("递归实现批次已提交执行队列");
    },
    onError: (error) => {
      invalidateExecutionState();
      message.error(`提交执行失败：${error.message}`);
    },
  });
  // 从旅程「推荐动作」发起：为当前根设计生成递归实现计划预览。
  const previewImplementationMutation = useMutation({
    mutationFn: (scopeId: string) => api.previewImplementationBatch(scopeId),
    onSuccess: () => {
      setActiveBottomTab("execution");
      invalidateExecutionState();
      message.success("已开始生成递归实现计划，可在“执行”面板查看进度");
    },
    onError: (error) => {
      invalidateExecutionState();
      message.error(`生成实现计划失败：${error.message}`);
    },
  });
  // 从旅程「阻塞原因」发起：重试细化失败的递归设计分支（提高深度/节点上限后重试）。
  const retryExpansionMutation = useMutation({
    mutationFn: (runId: string) =>
      api.retryExpansion(runId, { max_depth: 48, node_limit: 2000 }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["expansions", selectedProjectId] });
      void queryClient.invalidateQueries({ queryKey: ["scopes", selectedProjectId] });
      void queryClient.invalidateQueries({ queryKey: ["journey", selectedProjectId] });
      message.success("已重新发起递归细化，可稍后在架构视图查看进度");
    },
    onError: (error) => message.error(`重试细化失败：${error.message}`),
  });
  const approveCommandMutation = useMutation({
    mutationFn: (approvalId: string) =>
      api.approveImplementationCommand(approvalId),
    onSuccess: (task) => {
      setActiveBottomTab("execution");
      invalidateExecutionState();
      recordOperation({
        projectId: selectedProjectId,
        message: "已批准高风险命令执行一次",
        result: { run_id: task.run.id, approval: "approved" },
      });
    },
    onError: (error) => {
      recordOperation({
        projectId: selectedProjectId,
        status: "failed",
        message: "批准高风险命令失败",
        error: error.message,
      });
    },
  });
  const rejectCommandMutation = useMutation({
    mutationFn: (approvalId: string) =>
      api.rejectImplementationCommand(approvalId),
    onSuccess: (task) => {
      setActiveBottomTab("execution");
      invalidateExecutionState();
      recordOperation({
        projectId: selectedProjectId,
        message: "已拒绝高风险命令并寻找替代方案",
        result: { run_id: task.run.id, approval: "rejected" },
      });
    },
    onError: (error) => {
      invalidateExecutionState();
      message.error(`拒绝命令失败：${error.message}`);
    },
  });
  const reviseCommandMutation = useMutation({
    mutationFn: ({
      approvalId,
      suggestion,
    }: {
      approvalId: string;
      suggestion: string;
    }) => api.reviseImplementationCommand(approvalId, suggestion),
    onSuccess: (task) => {
      setActiveBottomTab("execution");
      invalidateExecutionState();
      message.success(
        task.run.stage === "waiting_approval"
          ? "已按建议生成新命令，请继续审批"
          : "已按建议生成安全命令并重新排队",
      );
    },
    onError: (error) => {
      invalidateExecutionState();
      message.error(`修改命令失败：${error.message}`);
    },
  });
  const selectSolutionMutation = useMutation({
    mutationFn: ({
      runId,
      payload,
    }: {
      runId: string;
      payload: { option_id?: string; custom_solution?: string };
    }) => api.selectImplementationRepairSolution(runId, payload),
    onSuccess: (action) => {
      setActiveBottomTab("execution");
      invalidateExecutionState();
      message.success("修复方案已受理，正在后台生成计划");
      recordOperation({
        projectId: selectedProjectId,
        message: "用户修复方案已受理",
        result: { action_request_id: action.id, target_id: action.target_id },
      });
    },
    onError: (error) => {
      invalidateExecutionState();
      message.error(`提交修复方案失败：${error.message}`);
      recordOperation({
        projectId: selectedProjectId,
        status: "failed",
        message: "生成用户修复方案失败",
        error: error.message,
      });
    },
  });
  const updateQueueMutation = useMutation({
    mutationFn: ({
      runId,
      patch,
    }: {
      runId: string;
      patch: { priority?: number; max_attempts?: number };
    }) => api.updateImplementationQueueItem(runId, patch),
    onSuccess: () => {
      invalidateExecutionState();
      message.success("队列设置已保存");
    },
    onError: (error) => {
      recordOperation({
        projectId: selectedProjectId,
        status: "failed",
        message: "调整实现队列失败",
        error: error.message,
      });
    },
  });
  const updateAutoReviewMutation = useMutation({
    mutationFn: ({
      runId,
      enabled,
    }: {
      runId: string;
      enabled: boolean;
    }) => api.updateImplementationAutoReview(runId, enabled),
    onSuccess: (task) => {
      invalidateExecutionState();
      message.success(
        task.run.auto_command_review
          ? "已开启命令自动审核"
          : "已关闭命令自动审核",
      );
    },
    onError: (error) => {
      invalidateExecutionState();
      message.error(`更新自动审核失败：${error.message}`);
    },
  });
  const retryProjectActionMutation = useMutation({
    mutationFn: api.retryProjectAction,
    onSuccess: () => {
      invalidateExecutionState();
      message.success("项目任务已重新排队");
    },
    onError: (error) => message.error(`项目任务重试失败：${error.message}`),
  });
  const approveProjectCommandMutation = useMutation({
    mutationFn: (approvalId: string) =>
      api.approveProjectActionCommand(approvalId),
    onSuccess: () => {
      invalidateExecutionState();
      message.success("已批准项目命令执行一次");
    },
    onError: (error) => message.error(`批准项目命令失败：${error.message}`),
  });
  const rejectProjectCommandMutation = useMutation({
    mutationFn: (approvalId: string) =>
      api.rejectProjectActionCommand(approvalId),
    onSuccess: () => {
      invalidateExecutionState();
      message.success("已拒绝项目命令");
    },
    onError: (error) => message.error(`拒绝项目命令失败：${error.message}`),
  });
  const updateProjectAutoReviewMutation = useMutation({
    mutationFn: ({
      runId,
      enabled,
    }: {
      runId: string;
      enabled: boolean;
    }) => api.updateProjectActionAutoReview(runId, enabled),
    onSuccess: (run) => {
      invalidateExecutionState();
      message.success(
        run.auto_command_review
          ? "已开启项目命令自动审核"
          : "已关闭项目命令自动审核",
      );
    },
    onError: (error) =>
      message.error(`更新项目自动审核失败：${error.message}`),
  });
  const selectProjectSolutionMutation = useMutation({
    mutationFn: ({
      runId,
      payload,
    }: {
      runId: string;
      payload: { option_id?: string; custom_solution?: string };
    }) => api.selectProjectActionSolution(runId, payload),
    onSuccess: () => {
      invalidateExecutionState();
      message.success("项目修复方案已受理，正在后台生成计划");
    },
    onError: (error) => {
      invalidateExecutionState();
      message.error(`提交项目修复方案失败：${error.message}`);
    },
  });
  const retryActionRequestMutation = useMutation({
    mutationFn: api.retryActionRequest,
    onSuccess: () => {
      invalidateExecutionState();
      message.success("后台操作已重新排队");
    },
    onError: (error) => message.error(`重试后台操作失败：${error.message}`),
  });
  const cancelActionRequestMutation = useMutation({
    mutationFn: api.cancelActionRequest,
    onSuccess: () => {
      invalidateExecutionState();
      message.success("后台操作已取消");
    },
    onError: (error) => message.error(`取消后台操作失败：${error.message}`),
  });
  const retryQueueMutation = useMutation({
    mutationFn: (runId: string) => api.retryImplementation(runId),
    onMutate: async (runId) => {
      await queryClient.cancelQueries({
        queryKey: ["implementationWorkbench", selectedProjectId],
      });
      queryClient.setQueryData(
        ["implementationWorkbench", selectedProjectId],
        (current: typeof implementationTasks | undefined) =>
          current?.map((task) =>
            task.run.id === runId
              ? {
                  ...task,
                  run: { ...task.run, status: "queued", stage: "queued" },
                  job: task.job
                    ? {
                        ...task.job,
                        status: "queued",
                        progress: 0,
                        error: undefined,
                        message: "组件实现任务已手动重试排队",
                      }
                    : task.job,
                }
              : task,
          ),
      );
      setActiveBottomTab("execution");
    },
    onSuccess: (run) => {
      setActiveBottomTab("execution");
      invalidateExecutionState();
      message.success("实现任务已重新排队，正在准备执行");
      recordOperation({
        projectId: selectedProjectId,
        message: "实现队列任务已重试",
        result: { run_id: run.id, scope_id: run.scope_id },
      });
    },
    onError: (error) => {
      invalidateExecutionState();
      message.error(`重试失败：${error.message}`);
      recordOperation({
        projectId: selectedProjectId,
        status: "failed",
        message: "重试实现任务失败",
        error: error.message,
      });
    },
    onSettled: () => {
      invalidateExecutionState();
    },
  });
  const completeQueueMutation = useMutation({
    mutationFn: (runId: string) => api.completeImplementation(runId),
    onSuccess: (run) => {
      invalidateExecutionState();
      message.success("实现任务已标记完成");
      recordOperation({
        projectId: selectedProjectId,
        message: "实现队列任务已手动完成",
        result: { run_id: run.id, scope_id: run.scope_id },
      });
    },
    onError: (error) => {
      invalidateExecutionState();
      message.error(`标记完成失败：${error.message}`);
    },
  });
  const cancelQueueMutation = useMutation({
    mutationFn: (jobId: string) => api.cancelJob(jobId),
    onSuccess: (job) => {
      invalidateExecutionState();
      message.success("任务已取消");
      recordOperation({
        projectId: selectedProjectId,
        message: "实现队列任务已取消",
        result: { job_id: job.id },
      });
    },
    onError: (error) => {
      invalidateExecutionState();
      message.error(`取消任务失败：${error.message}`);
    },
  });

  const dismissQueueMutation = useMutation({
    mutationFn: (runId: string) => api.dismissRun(runId),
    onSuccess: () => {
      invalidateExecutionState();
      message.success("任务已从队列移除");
    },
    onError: (error) => {
      invalidateExecutionState();
      message.error(`移除任务失败：${error.message}`);
    },
  });
  const dismissProjectActionMutation = useMutation({
    mutationFn: (runId: string) => api.dismissProjectAction(runId),
    onSuccess: () => {
      invalidateExecutionState();
      message.success("项目任务已从队列移除");
    },
    onError: (error) => {
      invalidateExecutionState();
      message.error(`移除项目任务失败：${error.message}`);
    },
  });
  const cancelProjectActionMutation = useMutation({
    mutationFn: (jobId: string) => api.cancelJob(jobId),
    onSuccess: () => {
      invalidateExecutionState();
      message.success("项目任务已取消");
    },
    onError: (error) => {
      invalidateExecutionState();
      message.error(`取消项目任务失败：${error.message}`);
    },
  });
  const dismissExpansionMutation = useMutation({
    mutationFn: (runId: string) => api.dismissExpansion(runId),
    onSuccess: () => {
      invalidateExecutionState();
      message.success("递归设计任务已从队列移除");
    },
    onError: (error) => {
      invalidateExecutionState();
      message.error(`移除递归设计任务失败：${error.message}`);
    },
  });
  const dismissPreviewJobMutation = useMutation({
    mutationFn: (jobId: string) => api.dismissPreviewJob(jobId),
    onSuccess: () => {
      invalidateExecutionState();
      message.success("预览任务已从队列移除");
    },
    onError: (error) => {
      invalidateExecutionState();
      message.error(`移除预览任务失败：${error.message}`);
    },
  });
  // 待办中心动作路由：把统一决策事项分发到既有 mutation。
  // 无法在此就地完成的动作（需补充文本 / 选项 / 表单）落到对应视图并占位提示。
  const handleDecisionAction = (decision: UserDecision, action: string) => {
    const ref = decision.detail_ref;
    switch (decision.decision_type) {
      case "command_approval": {
        const approvalId = refString(ref, "approval_id");
        if (!approvalId) break;
        if (action === "approve") {
          approveCommandMutation.mutate(approvalId);
          setActiveBottomTab("execution");
          return;
        }
        if (action === "reject") {
          rejectCommandMutation.mutate(approvalId);
          setActiveBottomTab("execution");
          return;
        }
        // revise 需要用户填写修改意见，交由底部执行面板承载。
        setActiveBottomTab("execution");
        message.info("请在底部“执行”面板中填写修改意见后提交");
        return;
      }
      case "project_action_approval": {
        const approvalId = refString(ref, "approval_id");
        if (approvalId) {
          if (action === "approve") {
            approveProjectCommandMutation.mutate(approvalId);
            setActiveBottomTab("execution");
            return;
          }
          if (action === "reject") {
            rejectProjectCommandMutation.mutate(approvalId);
            setActiveBottomTab("execution");
            return;
          }
          setActiveBottomTab("execution");
          message.info("请在底部“执行”面板中填写修改意见后提交");
          return;
        }
        // 草案确认 / 重新生成：目前仅“重新生成”有对应 mutation。
        const projectActionId = refString(ref, "project_action_id");
        if (projectActionId && action === "regenerate") {
          retryProjectActionMutation.mutate(projectActionId);
          setActiveBottomTab("queue");
          return;
        }
        // TODO: 项目任务草案“确认执行”尚未有独立入口，暂在底部队列中处理。
        setActiveBottomTab("queue");
        message.info("请在底部“队列”面板中确认并执行该项目任务");
        return;
      }
      case "batch_review": {
        const batchId = refString(ref, "batch_id");
        if (action === "retry_preview" && batchId) {
          retryPreviewJobMutation.mutate(batchId);
          setActiveBottomTab("queue");
          return;
        }
        if (action === "approve" && batchId) {
          approveBatchMutation.mutate(batchId);
          return;
        }
        // 其余动作（如查看任务树）导航到根设计的实现批次审阅界面。
        const rootScopeId = refString(ref, "root_scope_id");
        if (rootScopeId) setScope(rootScopeId);
        setCenterView("architecture");
        setDetailTarget({ kind: "design_scope" });
        message.info("请在右侧实现批次面板中审阅并提交该实现计划");
        return;
      }
      case "design_review": {
        // 设计确认 / 重新设计由架构视图的 InspectorPanel 承载。
        const scopeId = refString(ref, "scope_id");
        if (scopeId) setScope(scopeId);
        setCenterView("architecture");
        setDetailTarget({ kind: "design_scope" });
        message.info("请在右侧设计详情中确认或重新设计该层级");
        return;
      }
      case "solution_selection": {
        // 方案选择需要挑选具体选项，交由底部执行面板完成。
        setActiveBottomTab("execution");
        message.info("请在底部“执行”面板中选择修复方案");
        return;
      }
      default: {
        // TODO: 其余决策类型暂无就地入口。
        message.info("该事项暂需在对应面板中处理");
      }
    }
  };
  // 从 JourneyBar / DecisionInbox 选中待办事项：设为右侧详情目标并关闭抽屉。
  const handleSelectDecision = (decision: UserDecision) => {
    setDetailTarget({ kind: "decision", decision });
    setDecisionsDrawerOpen(false);
  };
  // 从旅程状态卡片的「推荐动作 / 阻塞原因」直接发起操作，给卡住的项目明确的下一步入口。
  const handleJourneyAction = (actionKind: string) => {
    switch (actionKind) {
      case "preview_implementation": {
        // 为当前根设计（无父级的顶层 scope）生成递归实现计划。
        const rootScope =
          scopes.find((item) => !item.parent_scope_id) ?? scopes[0];
        if (!rootScope) {
          message.warning("尚无可用的设计层级，请先完成架构设计");
          return;
        }
        previewImplementationMutation.mutate(rootScope.id);
        return;
      }
      case "retry_expansion": {
        // 重试细化失败的递归设计分支（取最近一次失败的扩展任务）。
        const failed = expansionTasks.find((run) => run.status === "failed");
        const target = failed ?? expansionTasks[0];
        if (!target) {
          message.warning("未找到可重试的递归细化任务");
          return;
        }
        retryExpansionMutation.mutate(target.id);
        return;
      }
      case "dismiss:design_expansion_failed": {
        // 已进入实现阶段后，忽略遗留的「设计分支细化失败」阻塞提示：
        // 将所有失败的递归细化任务移出队列（标记为完成），清除该阻塞项。
        const failedRuns = expansionTasks.filter(
          (run) => run.status === "failed",
        );
        if (failedRuns.length === 0) {
          message.info("没有需要忽略的细化失败任务");
          return;
        }
        failedRuns.forEach((run) => dismissExpansionMutation.mutate(run.id));
        message.success("已忽略设计分支细化失败提示");
        return;
      }
      default: {
        // 推荐动作的 action_kind 通常等于待办事项的 decision_type：
        // 找到对应待办并在右侧详情面板展开，让用户使用其可执行动作按钮。
        const decision = journeyQuery.data?.pending_decisions.find(
          (item) => item.decision_type === actionKind,
        );
        if (decision) {
          setDetailTarget({ kind: "decision", decision });
          return;
        }
        message.info("该动作暂无就地入口");
      }
    }
  };
  const resizePanel = (
    key: PanelSizeKey,
    event: ReactPointerEvent<HTMLDivElement>,
  ) => {
    event.preventDefault();
    const startX = event.clientX;
    const startY = event.clientY;
    const initial =
      key === "sidebar"
        ? sidebarWidth
        : key === "inspector"
          ? inspectorWidth
          : bottomHeight;
    const cursor = key === "bottom" ? "row-resize" : "col-resize";
    document.body.classList.add("is-resizing-panel");
    document.body.style.cursor = cursor;
    const update = (moveEvent: PointerEvent) => {
      const delta =
        key === "sidebar"
          ? moveEvent.clientX - startX
          : key === "inspector"
            ? startX - moveEvent.clientX
            : startY - moveEvent.clientY;
      const requested = clampPanelSize(key, initial + delta);
      const canvasMinimumWidth = 420;
      const next =
        key === "sidebar"
          ? clampPanelSize(
              key,
              Math.min(
                requested,
                window.innerWidth - inspectorWidth - canvasMinimumWidth,
              ),
            )
          : key === "inspector"
            ? clampPanelSize(
                key,
                Math.min(
                  requested,
                  window.innerWidth -
                    (sidebarCollapsed ? 0 : sidebarWidth) -
                    canvasMinimumWidth,
                ),
              )
            : clampPanelSize(
                key,
                Math.min(requested, window.innerHeight - 260),
              );
      if (key === "sidebar") setSidebarWidth(next);
      else if (key === "inspector") setInspectorWidth(next);
      else setBottomHeight(next);
    };
    const finish = () => {
      document.body.classList.remove("is-resizing-panel");
      document.body.style.cursor = "";
      window.removeEventListener("pointermove", update);
      window.removeEventListener("pointerup", finish);
      window.removeEventListener("pointercancel", finish);
    };
    window.addEventListener("pointermove", update);
    window.addEventListener("pointerup", finish);
    window.addEventListener("pointercancel", finish);
  };
  const resizeWithKeyboard = (
    key: PanelSizeKey,
    direction: -1 | 1,
  ) => {
    const step = 16 * direction;
    if (key === "sidebar") setSidebarWidth((value) => clampPanelSize(key, value + step));
    else if (key === "inspector") {
      setInspectorWidth((value) => clampPanelSize(key, value + step));
    } else {
      setBottomHeight((value) => clampPanelSize(key, value + step));
    }
  };

  useEffect(() => savePanelSize("sidebar", sidebarWidth), [sidebarWidth]);
  useEffect(() => savePanelSize("inspector", inspectorWidth), [inspectorWidth]);
  useEffect(() => savePanelSize("bottom", bottomHeight), [bottomHeight]);

  const workspaceStyle: WorkspaceStyle = {
    "--sidebar-width": `${sidebarWidth}px`,
    "--inspector-width": `${inspectorWidth}px`,
    "--bottom-height": `${bottomHeight}px`,
    "--visible-sidebar-width": sidebarCollapsed ? "0px" : `${sidebarWidth}px`,
    "--visible-bottom-height": bottomOpen ? `${bottomHeight}px` : "0px",
  };

  // 复用同一份 ExecutionPanel 配置：底部工作台与执行节点抽屉共享。
  const executionPanelElement = (
    <ExecutionPanel
      tasks={implementationTasks}
      projectActions={projectActionTasks}
      actionRequests={actionRequests}
      previewJobs={implementationPreviewJobs}
      cancellingPreviewJobId={
        dismissPreviewJobMutation.isPending
          ? dismissPreviewJobMutation.variables
          : undefined
      }
      onCancelPreviewJob={(job) => dismissPreviewJobMutation.mutate(job.id)}
      open
      decidingApprovalId={
        approveCommandMutation.isPending
          ? approveCommandMutation.variables
          : rejectCommandMutation.isPending
            ? rejectCommandMutation.variables
            : undefined
      }
      revisingApprovalId={
        reviseCommandMutation.isPending
          ? reviseCommandMutation.variables?.approvalId
          : undefined
      }
      selectingSolutionRunId={
        selectSolutionMutation.isPending
          ? selectSolutionMutation.variables?.runId
          : undefined
      }
      selectingSolutionOptionId={
        selectSolutionMutation.isPending
          ? selectSolutionMutation.variables?.payload.option_id ?? "__custom__"
          : undefined
      }
      retryingRunId={
        retryQueueMutation.isPending ? retryQueueMutation.variables : undefined
      }
      updatingAutoReviewRunId={
        updateAutoReviewMutation.isPending
          ? updateAutoReviewMutation.variables?.runId
          : undefined
      }
      onToggleAutoReview={(task, enabled) =>
        updateAutoReviewMutation.mutate({ runId: task.run.id, enabled })
      }
      onApproveCommand={(approval) => approveCommandMutation.mutate(approval.id)}
      onRejectCommand={(approval) => rejectCommandMutation.mutate(approval.id)}
      onReviseCommand={(approval, suggestion) =>
        reviseCommandMutation.mutate({ approvalId: approval.id, suggestion })
      }
      onSelectSolution={(task, payload) =>
        selectSolutionMutation.mutate({ runId: task.run.id, payload })
      }
      onRetry={(task) => retryQueueMutation.mutate(task.run.id)}
      onCancel={(task) =>
        task.run.job_id && cancelQueueMutation.mutate(task.run.job_id)
      }
      onRetryProjectAction={(run) => retryProjectActionMutation.mutate(run.id)}
      retryingProjectActionId={
        retryProjectActionMutation.isPending
          ? retryProjectActionMutation.variables
          : undefined
      }
      onCancelProjectAction={(run) =>
        run.job_id && cancelQueueMutation.mutate(run.job_id)
      }
      onApproveProjectCommand={(approval) =>
        approveProjectCommandMutation.mutate(approval.id)
      }
      onRejectProjectCommand={(approval) =>
        rejectProjectCommandMutation.mutate(approval.id)
      }
      updatingProjectAutoReviewId={
        updateProjectAutoReviewMutation.isPending
          ? updateProjectAutoReviewMutation.variables?.runId
          : undefined
      }
      selectingProjectSolutionId={
        selectProjectSolutionMutation.isPending
          ? selectProjectSolutionMutation.variables?.runId
          : undefined
      }
      selectingProjectSolutionOptionId={
        selectProjectSolutionMutation.isPending
          ? selectProjectSolutionMutation.variables?.payload.option_id ??
            "__custom__"
          : undefined
      }
      onToggleProjectAutoReview={(run, enabled) =>
        updateProjectAutoReviewMutation.mutate({ runId: run.id, enabled })
      }
      onSelectProjectSolution={(run, payload) =>
        selectProjectSolutionMutation.mutate({ runId: run.id, payload })
      }
      onRetryActionRequest={(action) =>
        retryActionRequestMutation.mutate(action.id)
      }
      onCancelActionRequest={(action) =>
        cancelActionRequestMutation.mutate(action.id)
      }
      retryingActionRequestId={
        retryActionRequestMutation.isPending
          ? retryActionRequestMutation.variables
          : undefined
      }
      cancellingActionRequestId={
        cancelActionRequestMutation.isPending
          ? cancelActionRequestMutation.variables
          : undefined
      }
    />
  );

  return (
    <div
      className={`workspace ${bottomOpen ? "workspace--with-log" : ""} ${
        sidebarCollapsed ? "workspace--sidebar-collapsed" : ""
      }`}
      style={workspaceStyle}
    >
      <ProjectSidebar
        projects={projects}
        scopes={scopes}
        onNewProject={() => setProjectModalOpen(true)}
        onSettings={() => setSettingsOpen(true)}
      />
      <header className="topbar">
        <div className="topbar__context">
          <Tooltip title="项目导航">
            <Button
              type="text"
              aria-pressed={sidebarCollapsed}
              icon={sidebarCollapsed ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />}
              onClick={() => setSidebarCollapsed((value) => !value)}
            />
          </Tooltip>
        </div>
        <div className="topbar__journey">
          <JourneyBar
            journey={journeyQuery.data}
            loading={journeyQuery.isLoading}
          />
        </div>
        <div className="topbar__status">
          {provider ? (
            <span className="provider-status">
              <CheckCircleFilled />
              {provider.model_name}
            </span>
          ) : (
            <button
              type="button"
              className="provider-status provider-status--missing"
              onClick={() => setSettingsOpen(true)}
            >
              配置模型
            </button>
          )}
          <Segmented<UiDetailMode>
            size="small"
            value={uiDetailMode}
            options={UI_DETAIL_MODE_OPTIONS}
            onChange={(value) => setUiDetailMode(value)}
          />
          <Tooltip title="待我处理">
            <Badge count={pendingDecisionCount} size="small" offset={[-2, 2]}>
              <Button
                icon={<BellOutlined />}
                onClick={() => setDecisionsDrawerOpen(true)}
              >
                待我处理
              </Button>
            </Badge>
          </Tooltip>
          <Button
            type={activeBottomTab === "execution" ? "primary" : "default"}
            ghost={activeBottomTab === "execution"}
            icon={<CodeOutlined />}
            onClick={() =>
              setActiveBottomTab((value) => value === "execution" ? undefined : "execution")
            }
          >
            执行
          </Button>
          <Button
            type={activeBottomTab === "queue" ? "primary" : "default"}
            ghost={activeBottomTab === "queue"}
            icon={<OrderedListOutlined />}
            onClick={() =>
              setActiveBottomTab((value) => value === "queue" ? undefined : "queue")
            }
          >
            队列{queueCount > 0 ? ` ${queueCount}` : ""}
          </Button>
          <Button
            type={activeBottomTab === "tasks" ? "primary" : "default"}
            ghost={activeBottomTab === "tasks"}
            icon={<BellOutlined />}
            onClick={() =>
              setActiveBottomTab((value) => value === "tasks" ? undefined : "tasks")
            }
          >
            任务{runningCount > 0 ? ` ${runningCount}` : ""}
          </Button>
          <Button
            type={activeBottomTab === "runtime" ? "primary" : "default"}
            ghost={activeBottomTab === "runtime"}
            icon={<PlayCircleOutlined />}
            onClick={() =>
              setActiveBottomTab((value) => value === "runtime" ? undefined : "runtime")
            }
          >
            启动
          </Button>
        </div>
      </header>
      <main className="canvas-area">
        <div className="center-toolbar">
          <Segmented<CenterView>
            size="small"
            value={centerView}
            options={CENTER_VIEW_OPTIONS}
            onChange={(value) => setCenterView(value)}
          />
        </div>
        <div className="center-body">
          {centerView === "architecture" ? (
            <ArchitectureWorkspaceView
              projectId={selectedProjectId}
              scopeId={selectedScopeId}
            />
          ) : centerView === "execution" ? (
            <ExecutionDagView
              graph={executionGraphQuery.data}
              scopes={scopes}
              loading={executionGraphQuery.isLoading}
              currentScopeId={selectedScopeId}
              selectedNodeId={
                detailTarget.kind === "execution_node"
                  ? detailTarget.node.id
                  : undefined
              }
              onSelectNode={(node) => {
                setDetailTarget({ kind: "execution_node", node });
                setExecutionDrawerOpen(true);
              }}
            />
          ) : (
            <div className="center-body__scroll">
              <ContextPanel projectId={selectedProjectId} />
            </div>
          )}
        </div>
      </main>
      <div className="inspector-host">
        <ReviewDetailPanel
          target={detailTarget}
          journey={journeyQuery.data}
          onDecisionAction={handleDecisionAction}
          onJourneyAction={handleJourneyAction}
          journeyActionPending={
            previewImplementationMutation.isPending ||
            retryExpansionMutation.isPending ||
            approveBatchMutation.isPending ||
            dismissExpansionMutation.isPending ||
            hasActivePreviewJob
          }
          inspectorSlot={
            <InspectorPanel
              project={project}
              scope={scope}
              scopes={scopes}
              repositoryAnalysis={repositoryAnalysisQuery.data ?? undefined}
              hasProvider={Boolean(provider?.has_api_key)}
              onImplementationStarted={() => {
                setActiveBottomTab("execution");
                invalidateExecutionState();
                window.setTimeout(() => {
                  invalidateExecutionState();
                }, 800);
              }}
              onSettings={() => setSettingsOpen(true)}
            />
          }
        />
      </div>
      {!sidebarCollapsed && (
        <div
          className="panel-resizer panel-resizer--sidebar"
          role="separator"
          aria-label="调整左侧项目面板宽度"
          aria-orientation="vertical"
          tabIndex={0}
          onPointerDown={(event) => resizePanel("sidebar", event)}
          onKeyDown={(event) => {
            if (event.key === "ArrowLeft") resizeWithKeyboard("sidebar", -1);
            if (event.key === "ArrowRight") resizeWithKeyboard("sidebar", 1);
          }}
        />
      )}
      <div
        className="panel-resizer panel-resizer--inspector"
        role="separator"
        aria-label="调整右侧属性面板宽度"
        aria-orientation="vertical"
        tabIndex={0}
        onPointerDown={(event) => resizePanel("inspector", event)}
        onKeyDown={(event) => {
          if (event.key === "ArrowLeft") resizeWithKeyboard("inspector", 1);
          if (event.key === "ArrowRight") resizeWithKeyboard("inspector", -1);
        }}
      />
      {bottomOpen && (
        <>
          <div
            className="panel-resizer panel-resizer--bottom"
            role="separator"
            aria-label="调整底部工作台高度"
            aria-orientation="horizontal"
            tabIndex={0}
            onPointerDown={(event) => resizePanel("bottom", event)}
            onKeyDown={(event) => {
              if (event.key === "ArrowUp") resizeWithKeyboard("bottom", 1);
              if (event.key === "ArrowDown") resizeWithKeyboard("bottom", -1);
            }}
          />
          <section className="bottom-workbench">
            <div className="bottom-workbench__tabs">
            {[
              ["execution", "执行"],
              ["queue", `队列 ${queueCount}`],
              ["tasks", `任务 ${runningCount}`],
              ["runtime", "项目启动"],
            ].map(([key, label]) => (
              <button
                type="button"
                key={key}
                className={activeBottomTab === key ? "is-active" : ""}
                onClick={() => setActiveBottomTab(key as typeof activeBottomTab)}
              >
                {label}
              </button>
            ))}
            <button
              type="button"
              className="bottom-workbench__close"
              onClick={() => setActiveBottomTab(undefined)}
            >
              ×
            </button>
            </div>
            <div className="bottom-workbench__content">
            {activeBottomTab === "execution" && executionPanelElement}
            {activeBottomTab === "queue" && (
              <QueuePanel
                tasks={implementationTasks}
                expansions={expansionTasks}
                projectActions={projectActionTasks}
                jobs={jobs}
                open
                updatingRunId={
                  updateQueueMutation.isPending
                    ? updateQueueMutation.variables?.runId
                    : undefined
                }
                retryingRunId={
                  retryQueueMutation.isPending
                    ? retryQueueMutation.variables
                    : undefined
                }
                completingRunId={
                  completeQueueMutation.isPending
                    ? completeQueueMutation.variables
                    : undefined
                }
                cancellingJobId={
                  cancelQueueMutation.isPending
                    ? cancelQueueMutation.variables
                    : undefined
                }
                retryingPreviewBatchId={
                  retryPreviewJobMutation.isPending
                    ? retryPreviewJobMutation.variables
                    : undefined
                }
                onUpdate={(task, patch) =>
                  updateQueueMutation.mutate({ runId: task.run.id, patch })
                }
                onRetry={(task) => retryQueueMutation.mutate(task.run.id)}
                onComplete={(task) => completeQueueMutation.mutate(task.run.id)}
                onCancel={(task) =>
                  task.run.job_id && cancelQueueMutation.mutate(task.run.job_id)
                }
                dismissingRunId={
                  dismissQueueMutation.isPending
                    ? dismissQueueMutation.variables
                    : undefined
                }
                onDismiss={(task) => dismissQueueMutation.mutate(task.run.id)}
                onRetryProjectAction={(run) =>
                  retryProjectActionMutation.mutate(run.id)
                }
                onDismissProjectAction={(run) =>
                  dismissProjectActionMutation.mutate(run.id)
                }
                onCancelProjectAction={(run) =>
                  run.job_id && cancelProjectActionMutation.mutate(run.job_id)
                }
                retryingProjectActionId={
                  retryProjectActionMutation.isPending
                    ? retryProjectActionMutation.variables
                    : undefined
                }
                dismissingProjectActionId={
                  dismissProjectActionMutation.isPending
                    ? dismissProjectActionMutation.variables
                    : undefined
                }
                onRetryPreview={(job) => {
                  const result = job.result as { batch_id?: string } | null;
                  if (result?.batch_id) {
                    retryPreviewJobMutation.mutate(result.batch_id);
                  }
                }}
                dismissingExpansionId={
                  dismissExpansionMutation.isPending
                    ? dismissExpansionMutation.variables
                    : undefined
                }
                onDismissExpansion={(expansion) =>
                  dismissExpansionMutation.mutate(expansion.id)
                }
                dismissingPreviewJobId={
                  dismissPreviewJobMutation.isPending
                    ? dismissPreviewJobMutation.variables
                    : undefined
                }
                onDismissPreviewJob={(job) =>
                  dismissPreviewJobMutation.mutate(job.id)
                }
              />
            )}
            {activeBottomTab === "tasks" && <TaskLog jobs={jobs} open />}
            {activeBottomTab === "runtime" && (
              <RuntimePanel projectId={selectedProjectId} />
            )}
            </div>
          </section>
        </>
      )}
      <ExecutionNodeDrawer
        node={
          detailTarget.kind === "execution_node" ? detailTarget.node : undefined
        }
        open={executionDrawerOpen}
        onClose={() => setExecutionDrawerOpen(false)}
        executionPanelSlot={executionPanelElement}
      />
      <Drawer
        title="待我处理"
        placement="right"
        width={420}
        open={decisionsDrawerOpen}
        onClose={() => setDecisionsDrawerOpen(false)}
      >
        <DecisionInbox
          decisions={userDecisions}
          loading={userDecisionsQuery.isLoading}
          selectedDecisionId={
            detailTarget.kind === "decision"
              ? detailTarget.decision.id
              : undefined
          }
          onSelectDecision={handleSelectDecision}
          onAction={handleDecisionAction}
        />
      </Drawer>
      <NewProjectModal
        open={projectModalOpen}
        defaultRoot={settingsQuery.data?.default_projects_root}
        onClose={() => setProjectModalOpen(false)}
      />
      <SettingsModal
        open={settingsOpen}
        settings={settingsQuery.data}
        provider={provider}
        onClose={() => setSettingsOpen(false)}
      />
    </div>
  );
}
