import {
  BellOutlined,
  CheckCircleFilled,
  CodeOutlined,
  MenuFoldOutlined,
  MenuUnfoldOutlined,
  OrderedListOutlined,
  PlayCircleOutlined,
} from "@ant-design/icons";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { App as AntApp, Breadcrumb, Button, Tooltip } from "antd";
import {
  useEffect,
  useMemo,
  useState,
  type CSSProperties,
  type PointerEvent as ReactPointerEvent,
} from "react";

import { api } from "./api";
import { DesignCanvas } from "./components/DesignCanvas";
import { ExecutionPanel } from "./components/ExecutionPanel";
import { InspectorPanel } from "./components/InspectorPanel";
import { NewProjectModal } from "./components/NewProjectModal";
import { ProjectSidebar } from "./components/ProjectSidebar";
import { QueuePanel } from "./components/QueuePanel";
import { RuntimePanel } from "./components/RuntimePanel";
import { SettingsModal } from "./components/SettingsModal";
import { TaskLog } from "./components/TaskLog";
import { useEventStream } from "./hooks/useEventStream";
import { recordOperation } from "./operationLog";
import { useWorkspaceStore } from "./store";
import {
  clampPanelSize,
  loadPanelSize,
  savePanelSize,
  type PanelSizeKey,
} from "./utils/panelSizing";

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
  const graphQuery = useQuery({
    queryKey: ["graph", selectedScopeId],
    queryFn: () => api.graph(selectedScopeId!),
    enabled: Boolean(selectedScopeId),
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
          job.kind === "implementation" &&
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
  const implementationTasks = workbenchQuery.data ?? [];
  const expansionTasks = expansionsQuery.data ?? [];
  const projectActionTasks = projectActionsQuery.data ?? [];
  const implementationPreviewJobs = jobs.filter(
    (job) => job.kind === "implementation_preview",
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
  };
  const retryPreviewJobMutation = useMutation({
    mutationFn: (batchId: string) => api.retryImplementationBatchPreview(batchId),
    onSuccess: () => {
      setActiveBottomTab("queue");
      invalidateExecutionState();
      message.success("递归实现计划已重新加入生成队列");
    },
    onError: (error) => {
      invalidateExecutionState();
      message.error(`重试失败：${error.message}`);
    },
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
          <Breadcrumb
            items={[
              { title: project?.name ?? "未选择项目" },
              ...(graphQuery.data?.breadcrumbs ?? []).map((item) => ({
                title: (
                  <button
                    className="breadcrumb-button"
                    type="button"
                    onClick={() => {
                      setScope(item.id);
                      recordOperation({
                        projectId: selectedProjectId,
                        message: `已通过面包屑切换到设计层级：${item.name}`,
                        result: { scope_id: item.id },
                      });
                    }}
                  >
                    {item.name}
                  </button>
                ),
              })),
            ]}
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
        <DesignCanvas
          scopeId={selectedScopeId}
          scopes={scopes}
          readOnly={Boolean(
            scope?.status === "implementing" ||
              (project?.kind === "existing" &&
                repositoryAnalysisQuery.data &&
                repositoryAnalysisQuery.data.status !== "completed"),
          )}
        />
      </main>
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
            {activeBottomTab === "execution" && (
              <ExecutionPanel
                tasks={implementationTasks}
                projectActions={projectActionTasks}
                actionRequests={actionRequests}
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
                    ? selectSolutionMutation.variables?.payload.option_id ??
                      "__custom__"
                    : undefined
                }
                retryingRunId={
                  retryQueueMutation.isPending
                    ? retryQueueMutation.variables
                    : undefined
                }
                updatingAutoReviewRunId={
                  updateAutoReviewMutation.isPending
                    ? updateAutoReviewMutation.variables?.runId
                    : undefined
                }
                onToggleAutoReview={(task, enabled) =>
                  updateAutoReviewMutation.mutate({
                    runId: task.run.id,
                    enabled,
                  })
                }
                onApproveCommand={(approval) =>
                  approveCommandMutation.mutate(approval.id)
                }
                onRejectCommand={(approval) =>
                  rejectCommandMutation.mutate(approval.id)
                }
                onReviseCommand={(approval, suggestion) =>
                  reviseCommandMutation.mutate({
                    approvalId: approval.id,
                    suggestion,
                  })
                }
                onSelectSolution={(task, payload) =>
                  selectSolutionMutation.mutate({
                    runId: task.run.id,
                    payload,
                  })
                }
                onRetry={(task) => retryQueueMutation.mutate(task.run.id)}
                onRetryProjectAction={(run) =>
                  retryProjectActionMutation.mutate(run.id)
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
                    ? selectProjectSolutionMutation.variables?.payload
                        .option_id ?? "__custom__"
                    : undefined
                }
                onToggleProjectAutoReview={(run, enabled) =>
                  updateProjectAutoReviewMutation.mutate({
                    runId: run.id,
                    enabled,
                  })
                }
                onSelectProjectSolution={(run, payload) =>
                  selectProjectSolutionMutation.mutate({
                    runId: run.id,
                    payload,
                  })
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
            )}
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
                onRetryPreview={(job) => {
                  const result = job.result as { batch_id?: string } | null;
                  if (result?.batch_id) {
                    retryPreviewJobMutation.mutate(result.batch_id);
                  }
                }}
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
