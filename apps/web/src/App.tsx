import {
  BellOutlined,
  CheckCircleFilled,
  MenuFoldOutlined,
} from "@ant-design/icons";
import { useQuery } from "@tanstack/react-query";
import { Breadcrumb, Button, Tooltip } from "antd";
import { useEffect, useMemo, useState } from "react";

import { api } from "./api";
import { DesignCanvas } from "./components/DesignCanvas";
import { InspectorPanel } from "./components/InspectorPanel";
import { NewProjectModal } from "./components/NewProjectModal";
import { ProjectSidebar } from "./components/ProjectSidebar";
import { SettingsModal } from "./components/SettingsModal";
import { TaskLog } from "./components/TaskLog";
import { useEventStream } from "./hooks/useEventStream";
import { recordOperation } from "./operationLog";
import { useWorkspaceStore } from "./store";

export default function App() {
  useEventStream();
  const [projectModalOpen, setProjectModalOpen] = useState(false);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [logOpen, setLogOpen] = useState(false);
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

  const projects = projectsQuery.data ?? [];
  const scopes = scopesQuery.data ?? [];
  const project = projects.find((item) => item.id === selectedProjectId);
  const scope = scopes.find((item) => item.id === selectedScopeId);
  const provider = providersQuery.data?.find((item) => item.is_active);
  const runningCount = useMemo(
    () => jobs.filter((job) => job.status === "running" || job.status === "queued").length,
    [jobs],
  );

  return (
    <div className={`workspace ${logOpen ? "workspace--with-log" : ""}`}>
      <ProjectSidebar
        projects={projects}
        scopes={scopes}
        onNewProject={() => setProjectModalOpen(true)}
        onSettings={() => setSettingsOpen(true)}
      />
      <header className="topbar">
        <div className="topbar__context">
          <Tooltip title="项目导航">
            <Button type="text" icon={<MenuFoldOutlined />} />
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
            type={logOpen ? "primary" : "default"}
            ghost={logOpen}
            icon={<BellOutlined />}
            onClick={() => setLogOpen((value) => !value)}
          >
            任务{runningCount > 0 ? ` ${runningCount}` : ""}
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
        onSettings={() => setSettingsOpen(true)}
      />
      <TaskLog jobs={jobs} open={logOpen} />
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
