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
import { Breadcrumb, Button, Tooltip } from "antd";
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
  const jobsQuery = useQuery({
    queryKey: ["jobs", selectedProjectId],
    queryFn: () => api.jobs(selectedProjectId),
    refetchInterval: 5_000,
  });
  const queueQuery = useQuery({
    queryKey: ["implementationQueue", selectedProjectId],
    queryFn: () => api.implementationQueue(selectedProjectId),
    enabled: Boolean(selectedProjectId),
    refetchInterval: 5_000,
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

  const projects = projectsQuery.data ?? [];
  const scopes = scopesQuery.data ?? [];
  const project = projects.find((item) => item.id === selectedProjectId);
  const scope = scopes.find((item) => item.id === selectedScopeId);
  const provider = providersQuery.data?.find((item) => item.is_active);
  const implementationQueue = queueQuery.data ?? [];
  const runningCount = useMemo(
    () => jobs.filter((job) => job.status === "running" || job.status === "queued").length,
    [jobs],
  );
  const queueCount = implementationQueue.length;
  const bottomOpen = Boolean(activeBottomTab);
  const invalidateExecutionState = () => {
    void queryClient.invalidateQueries({ queryKey: ["jobs", selectedProjectId] });
    void queryClient.invalidateQueries({ queryKey: ["implementationQueue", selectedProjectId] });
    void queryClient.invalidateQueries({ queryKey: ["scopes", selectedProjectId] });
  };
  const retryImplementationMutation = useMutation({
    mutationFn: (jobId: string) => api.retryImplementationJob(jobId),
    onSuccess: (run) => {
      setActiveBottomTab("execution");
      invalidateExecutionState();
      recordOperation({
        projectId: selectedProjectId,
        message: "组件实现任务已重新启动",
        result: { run_id: run.id, scope_id: run.scope_id },
      });
    },
    onError: (error) => {
      recordOperation({
        projectId: selectedProjectId,
        status: "failed",
        message: "重试组件实现失败",
        error: error.message,
      });
    },
  });
  const confirmCommandMutation = useMutation({
    mutationFn: (jobId: string) => api.confirmImplementationCommand(jobId),
    onSuccess: (run) => {
      setActiveBottomTab("execution");
      invalidateExecutionState();
      recordOperation({
        projectId: selectedProjectId,
        message: "已确认失败命令并继续组件实现",
        result: { run_id: run.id, scope_id: run.scope_id },
      });
    },
    onError: (error) => {
      recordOperation({
        projectId: selectedProjectId,
        status: "failed",
        message: "确认失败命令失败",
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
  const retryQueueMutation = useMutation({
    mutationFn: (runId: string) => api.retryImplementation(runId),
    onSuccess: (run) => {
      setActiveBottomTab("queue");
      invalidateExecutionState();
      recordOperation({
        projectId: selectedProjectId,
        message: "实现队列任务已重试",
        result: { run_id: run.id, scope_id: run.scope_id },
      });
    },
  });
  const completeQueueMutation = useMutation({
    mutationFn: (runId: string) => api.completeImplementation(runId),
    onSuccess: (run) => {
      invalidateExecutionState();
      recordOperation({
        projectId: selectedProjectId,
        message: "实现队列任务已手动完成",
        result: { run_id: run.id, scope_id: run.scope_id },
      });
    },
  });
  const cancelQueueMutation = useMutation({
    mutationFn: (jobId: string) => api.cancelJob(jobId),
    onSuccess: (job) => {
      invalidateExecutionState();
      recordOperation({
        projectId: selectedProjectId,
        message: "实现队列任务已取消",
        result: { job_id: job.id },
      });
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
        <DesignCanvas scopeId={selectedScopeId} scopes={scopes} />
      </main>
      <InspectorPanel
        project={project}
        scope={scope}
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
                jobs={jobs}
                open
                confirmingJobId={confirmCommandMutation.variables}
                retryingJobId={retryImplementationMutation.variables}
                onConfirmCommand={(job) => confirmCommandMutation.mutate(job.id)}
                onRetry={(job) => retryImplementationMutation.mutate(job.id)}
              />
            )}
            {activeBottomTab === "queue" && (
              <QueuePanel
                queue={implementationQueue}
                jobs={jobs}
                open
                updatingRunId={updateQueueMutation.variables?.runId}
                retryingRunId={retryQueueMutation.variables}
                completingRunId={completeQueueMutation.variables}
                cancellingJobId={cancelQueueMutation.variables}
                onUpdate={(run, patch) =>
                  updateQueueMutation.mutate({ runId: run.id, patch })
                }
                onRetry={(run) => retryQueueMutation.mutate(run.id)}
                onComplete={(run) => completeQueueMutation.mutate(run.id)}
                onCancel={(run) => run.job_id && cancelQueueMutation.mutate(run.job_id)}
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
