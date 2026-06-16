import {
  BranchesOutlined,
  FolderOpenOutlined,
  PlusOutlined,
  SettingOutlined,
} from "@ant-design/icons";
import { Badge, Button, Empty, Tooltip } from "antd";

import { recordOperation } from "../operationLog";
import { useWorkspaceStore } from "../store";
import type { DesignScope, Project } from "../types";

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
  const selectedProjectId = useWorkspaceStore((state) => state.selectedProjectId);
  const selectedScopeId = useWorkspaceStore((state) => state.selectedScopeId);
  const setProject = useWorkspaceStore((state) => state.setProject);
  const setScope = useWorkspaceStore((state) => state.setScope);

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
        <span>项目</span>
        <Tooltip title="新建或导入项目">
          <Button
            size="small"
            type="text"
            icon={<PlusOutlined />}
            onClick={onNewProject}
          />
        </Tooltip>
      </div>
      <div className="project-list">
        {projects.length === 0 ? (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="还没有项目" />
        ) : (
          projects.map((project) => (
            <button
              type="button"
              key={project.id}
              className={`project-item ${
                selectedProjectId === project.id ? "is-active" : ""
              }`}
              onClick={() => {
                setProject(project.id);
                recordOperation({
                  projectId: project.id,
                  message: `已切换到项目：${project.name}`,
                });
              }}
            >
              <FolderOpenOutlined />
              <span>
                <strong>{project.name}</strong>
                <small>{project.kind === "existing" ? "已导入" : "新项目"}</small>
              </span>
            </button>
          ))
        )}
      </div>
      {selectedProjectId && (
        <>
          <div className="sidebar-heading sidebar-heading--scopes">
            <span>设计层级</span>
            <BranchesOutlined />
          </div>
          <div className="scope-tree">
            {scopes.map((scope) => (
              <button
                type="button"
                key={scope.id}
                className={`scope-item ${
                  selectedScopeId === scope.id ? "is-active" : ""
                }`}
                style={{ paddingLeft: 14 + scope.depth * 16 }}
                onClick={() => {
                  setScope(scope.id);
                  recordOperation({
                    projectId: selectedProjectId,
                    message: `已切换到设计层级：${scope.name}`,
                    result: { scope_id: scope.id, revision: scope.revision },
                  });
                }}
              >
                <Badge color={statusColors[scope.status]} />
                <span title={scope.name}>{scope.name}</span>
                <small>v{scope.revision}</small>
              </button>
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
