import { useQuery } from "@tanstack/react-query";
import { Space, Tag, Typography } from "antd";

import { api } from "../api";
import { useWorkspaceStore } from "../store";
import type { DesignNode, DesignScope } from "../types";
import { ArchitectureActionPanel } from "./ArchitectureActionPanel";
import { DesignCanvas } from "./DesignCanvas";

interface ArchitectureWorkspaceViewProps {
  projectId?: string;
  scopeId?: string;
}

// 统一视觉标签语义：把设计状态收敛到五种阶段标签。
type ScopeVisualLabel =
  | "exploring"
  | "structurally_stable"
  | "implementation_ready"
  | "implemented"
  | "needs_review";

const SCOPE_VISUAL_LABELS: Record<
  ScopeVisualLabel,
  { text: string; color: string }
> = {
  exploring: { text: "探索中", color: "default" },
  structurally_stable: { text: "结构稳定", color: "blue" },
  implementation_ready: { text: "可实现", color: "cyan" },
  implemented: { text: "已实现", color: "green" },
  needs_review: { text: "待复核", color: "gold" },
};

// 从 DesignScope.status / implementation_status 推导统一视觉标签。
function resolveVisualLabel(scope?: DesignScope): ScopeVisualLabel {
  if (!scope) return "exploring";
  switch (scope.status) {
    case "draft":
      return "exploring";
    case "awaiting_approval":
    case "stale":
    case "failed":
      return "needs_review";
    case "approved":
      // 已确认：依据实现状态区分结构稳定与可实现。
      return scope.implementation_status &&
        scope.implementation_status !== "not_started"
        ? "implementation_ready"
        : "structurally_stable";
    case "implementing":
      return "implementation_ready";
    case "implemented":
      return "implemented";
    default:
      return "exploring";
  }
}

export function ArchitectureWorkspaceView({
  projectId,
  scopeId,
}: ArchitectureWorkspaceViewProps) {
  const selectedNode = useWorkspaceStore((state) => state.selectedNode);

  // DesignCanvas 需要项目下的全部 scopes 才能渲染子层级钻取；此处独立拉取。
  const scopesQuery = useQuery({
    queryKey: ["scopes", projectId],
    queryFn: () => api.scopes(projectId!),
    enabled: Boolean(projectId),
  });
  const scopes = scopesQuery.data ?? [];
  const activeScope = scopes.find((item) => item.id === scopeId);

  const visualLabel = resolveVisualLabel(activeScope);
  const visual = SCOPE_VISUAL_LABELS[visualLabel];

  // 回调先用占位实现，真正的 mutation 集成在主流程（Task 9）接入。
  const handleAddNode = () => {
    console.info("[architecture] add node placeholder");
  };
  const handleExpandNode = (node: DesignNode) => {
    console.info("[architecture] expand node placeholder", node.node_key);
  };
  const handleEditNode = (node: DesignNode) => {
    console.info("[architecture] edit node placeholder", node.node_key);
  };
  const handleDeleteNode = (node: DesignNode) => {
    console.info("[architecture] delete node placeholder", node.node_key);
  };
  const handleStopExpansion = () => {
    console.info("[architecture] stop expansion placeholder");
  };
  const handleSuggestExpansion = () => {
    console.info("[architecture] suggest expansion placeholder");
  };
  const handleApproveScope = () => {
    console.info("[architecture] approve scope placeholder");
  };

  return (
    <div style={{ display: "flex", height: "100%", width: "100%" }}>
      <div
        style={{
          flex: 1,
          minWidth: 0,
          display: "flex",
          flexDirection: "column",
        }}
      >
        {/* 直接改动 DesignCanvas 内节点渲染成本较高，因此在顶部工具条统一展示当前 scope 的视觉标签。 */}
        <div
          style={{
            padding: "8px 12px",
            borderBottom: "1px solid #e5e7eb",
          }}
        >
          <Space size={8}>
            <Typography.Text strong>
              {activeScope?.name ?? "架构主视图"}
            </Typography.Text>
            <Tag color={visual.color}>{visual.text}</Tag>
          </Space>
        </div>
        <div style={{ flex: 1, minHeight: 0 }}>
          <DesignCanvas scopeId={scopeId} scopes={scopes} />
        </div>
      </div>
      <div style={{ width: 320, flexShrink: 0, overflow: "hidden" }}>
        <ArchitectureActionPanel
          scope={activeScope}
          selectedNode={selectedNode}
          onAddNode={handleAddNode}
          onExpandNode={handleExpandNode}
          onEditNode={handleEditNode}
          onDeleteNode={handleDeleteNode}
          onStopExpansion={handleStopExpansion}
          onSuggestExpansion={handleSuggestExpansion}
          onApproveScope={handleApproveScope}
        />
      </div>
    </div>
  );
}
