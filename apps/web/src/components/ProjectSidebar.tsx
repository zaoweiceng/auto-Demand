import {
  BranchesOutlined,
  DeleteOutlined,
  DownOutlined,
  FolderOpenOutlined,
  PlusOutlined,
  RightOutlined,
  SettingOutlined,
} from "@ant-design/icons";
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { App as AntApp, Badge, Button, Empty, Popconfirm, Tooltip } from "antd";
import { useEffect, useMemo, useState } from "react";

import { api } from "../api";
import { recordOperation } from "../operationLog";
import { useWorkspaceStore } from "../store";
import type { DesignScope, Project } from "../types";
import { visibleScopeTree } from "../utils/scopeTree";

const statusColors: Record<string, string> = {
  draft: "#94a3b8",
  awaiting_approval: "#f59e0b",
  approved: "#22c55e",
  stale: "#ef4444",
  implementing: "#6366f1",
  implemented: "#0ea5e9",
  failed: "#dc2626",
};

interface Props {
  projects: Project[];
  scopes: DesignScope[];
  onNewProject: () => void;
  onSettings: () => void;
}

export function ProjectSidebar({
  projects,
  scopes,
  onNewProject,
  onSettings,
}: Props) {
  const { message } = AntApp.useApp();
  const selectedProjectId = useWorkspaceStore((state) => state.selectedProjectId);
  const selectedScopeId = useWorkspaceStore((state) => state.selectedScopeId);
  const setProject = useWorkspaceStore((state) => state.setProject);
  const setScope = useWorkspaceStore((state) => state.setScope);
  const queryClient = useQueryClient();
  const [projectsCollapsed, setProjectsCollapsed] = useState(false);
  const [collapsedScopeIds, setCollapsedScopeIds] = useState<Set<string>>(new Set());
  const scopeById = useMemo(
    () => new Map(scopes.map((scope) => [scope.id, scope])),
    [scopes],
  );
  const childCounts = useMemo(() => {
    const counts = new Map<string, number>();
    scopes.forEach((scope) => {
      const parentId = scope.display_parent_scope_id ?? scope.parent_scope_id;
      if (parentId) counts.set(parentId, (counts.get(parentId) ?? 0) + 1);
    });
    return counts;
  }, [scopes]);
  useEffect(() => {
    if (!selectedScopeId) return;
    setCollapsedScopeIds((current) => {
      const next = new Set(current);
      let item = scopeById.get(selectedScopeId);
      // 展示父链可能存在环形数据，用 visited 防止 while 循环死锁卡死主线程。
      const visited = new Set<string>();
      while (item) {
        if (visited.has(item.id)) break;
        visited.add(item.id);
        const parentId = item.display_parent_scope_id ?? item.parent_scope_id;
        if (!parentId) break;
        next.delete(parentId);
        item = scopeById.get(parentId);
      }
      return next;
    });
  }, [scopeById, selectedScopeId]);
  const visibleScopes = visibleScopeTree(scopes, collapsedScopeIds);
  const deleteProjectMutation = useMutation({
    mutationFn: (projectId: string) => api.deleteProject(projectId),
    onSuccess: (_unused, projectId) => {
      const removed = projects.find((project) => project.id === projectId);
      if (selectedProjectId === projectId) {
        const nextProject = projects.find((project) => project.id !== projectId);
        setProject(nextProject?.id);
      }
      void queryClient.invalidateQueries({ queryKey: ["projects"] });
      void queryClient.invalidateQueries({ queryKey: ["scopes"] });
      void queryClient.invalidateQueries({ queryKey: ["jobs"] });
      recordOperation({
        message: `已移除项目：${removed?.name ?? projectId}`,
        result: { project_id: projectId },
      });
      message.success("项目已移除");
    },
    onError: (error) => message.error(`移除项目失败：${error.message}`),
  });

  return (
    <aside className="project-sidebar">
      <div className="brand">
        <div className="brand__mark">A</div>
        <div>
          <strong>AutoDemand</strong>
          <span>需求设计工作台</span>
        </div>
      </div>
      <div className="sidebar-heading">
        <button
          type="button"
          className="sidebar-heading__toggle"
          onClick={() => setProjectsCollapsed((value) => !value)}
        >
          {projectsCollapsed ? <RightOutlined /> : <DownOutlined />}
          <span>项目</span>
        </button>
        <div className="sidebar-heading__actions">
          <Tooltip title="新建或导入项目">
            <Button
              size="small"
              type="text"
              icon={<PlusOutlined />}
              onClick={onNewProject}
            />
          </Tooltip>
        </div>
      </div>
      {!projectsCollapsed && (
        <div className="project-list">
          {projects.length === 0 ? (
            <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="还没有项目" />
          ) : (
            projects.map((project) => (
              <div
                key={project.id}
                className={`project-row ${
                  selectedProjectId === project.id ? "is-active" : ""
                }`}
              >
                <button
                  type="button"
                  className="project-item"
                  onClick={() => {
                    setProject(project.id);
                    recordOperation({
                      projectId: project.id,
                      message: `已切换到项目：${project.name}`,
                    });
                  }}
                >
                  <FolderOpenOutlined />
                  <strong title={project.name}>{project.name}</strong>
                </button>
                <Popconfirm
                  title="移除项目？"
                  description="仅从 AutoDemand 列表移除，不删除项目目录文件。"
                  okText="移除"
                  cancelText="取消"
                  okButtonProps={{ danger: true }}
                  onConfirm={() => deleteProjectMutation.mutate(project.id)}
                >
                  <Tooltip title="移除项目">
                    <Button
                      size="small"
                      type="text"
                      danger
                      icon={<DeleteOutlined />}
                      loading={
                        deleteProjectMutation.isPending &&
                        deleteProjectMutation.variables === project.id
                      }
                    />
                  </Tooltip>
                </Popconfirm>
              </div>
            ))
          )}
        </div>
      )}
      {selectedProjectId && (
        <>
          <div className="sidebar-heading sidebar-heading--scopes">
            <span>设计层级</span>
            <BranchesOutlined />
          </div>
          <div className="scope-tree">
            {visibleScopes.map((scope) => (
              <div
                key={scope.id}
                className={`scope-item ${
                  selectedScopeId === scope.id ? "is-active" : ""
                }`}
                style={{ paddingLeft: 14 + scope.treeDepth * 16 }}
              >
                {childCounts.has(scope.id) ? (
                  <button
                    type="button"
                    className="scope-item__toggle"
                    aria-label={collapsedScopeIds.has(scope.id) ? "展开" : "折叠"}
                    onClick={() =>
                      setCollapsedScopeIds((current) => {
                        const next = new Set(current);
                        if (next.has(scope.id)) next.delete(scope.id);
                        else next.add(scope.id);
                        return next;
                      })
                    }
                  >
                    {collapsedScopeIds.has(scope.id) ? <RightOutlined /> : <DownOutlined />}
                  </button>
                ) : (
                  <span className="scope-item__spacer" />
                )}
                <Badge color={statusColors[scope.status]} />
                <button
                  type="button"
                  className="scope-item__label"
                  title={scope.name}
                  onClick={() => {
                    setScope(scope.id);
                    recordOperation({
                      projectId: selectedProjectId,
                      message: `已切换到设计层级：${scope.name}`,
                      result: { scope_id: scope.id, revision: scope.revision },
                    });
                  }}
                >
                  {scope.name}
                </button>
                <small>v{scope.revision}</small>
              </div>
            ))}
            {scopes.length === 0 && (
              <p className="scope-tree__empty">完成需求细化后生成架构</p>
            )}
          </div>
        </>
      )}
      <button type="button" className="settings-button" onClick={onSettings}>
        <SettingOutlined />
        系统与模型配置
      </button>
    </aside>
  );
}
