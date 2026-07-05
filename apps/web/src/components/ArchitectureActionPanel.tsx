import {
  ApartmentOutlined,
  CheckOutlined,
  DeleteOutlined,
  EditOutlined,
  NodeExpandOutlined,
  PauseCircleOutlined,
  PlusOutlined,
} from "@ant-design/icons";
import { Button, Card, Descriptions, Empty, Space, Tag, Typography } from "antd";

import { designStatusLabels } from "../localization";
import { useWorkspaceStore } from "../store";
import type { DesignNode, DesignScope } from "../types";

interface ArchitectureActionPanelProps {
  scope?: DesignScope;
  selectedNode?: DesignNode;
  busy?: boolean;
  onAddNode?: () => void; // 新增功能节点
  onExpandNode?: (node: DesignNode) => void; // 扩展已有节点（生成子层级）
  onEditNode?: (node: DesignNode) => void; // 修改节点说明/边界
  onDeleteNode?: (node: DesignNode) => void; // 删除节点
  onStopExpansion?: () => void; // 标记停止细化
  onSuggestExpansion?: () => void; // 标记建议继续细化
  onApproveScope?: () => void; // 确认设计
}

// 仅在本组件内使用的局部标签常量，避免修改全局 localization。
const ACTION_LABELS = {
  addNode: "新增功能",
  expandNode: "扩展节点",
  editNode: "修改节点",
  deleteNode: "删除节点",
  stopExpansion: "停止细化",
  suggestExpansion: "建议继续细化",
  approveScope: "确认设计",
} as const;

// 从 node.details 中安全读取字符串数组，用于 advanced 模式的引用展示。
function readRefs(
  details: Record<string, unknown> | undefined,
  key: string,
): string[] {
  const value = details?.[key];
  if (Array.isArray(value)) {
    return value.map((item) => String(item)).filter(Boolean);
  }
  return [];
}

export function ArchitectureActionPanel({
  scope,
  selectedNode,
  busy = false,
  onAddNode,
  onExpandNode,
  onEditNode,
  onDeleteNode,
  onStopExpansion,
  onSuggestExpansion,
  onApproveScope,
}: ArchitectureActionPanelProps) {
  const uiDetailMode = useWorkspaceStore((state) => state.uiDetailMode);
  const hasNode = Boolean(selectedNode);
  const nodeDisabled = busy || !hasNode;

  // 仅在设计待审阅（draft / awaiting_approval）时才允许“确认设计”。
  // 一旦已确认、细化中、实现中或已实现，都不应再点击确认。
  const canApprove =
    !busy &&
    Boolean(scope) &&
    (scope?.status === "draft" || scope?.status === "awaiting_approval");
  const approveHint =
    scope && !canApprove && !busy
      ? scope.status === "approved"
        ? "设计已确认，无需重复操作"
        : scope.status === "implementing" || scope.status === "implemented"
          ? "该设计已进入实现阶段"
          : scope.status === "stale"
            ? "设计已过期，请先重新设计"
            : ""
      : "";

  // 各模式共享的“新增/确认”层级级动作。
  const scopeLevelActions = (
    <Space direction="vertical" style={{ width: "100%" }} size={8}>
      <Button
        block
        icon={<PlusOutlined />}
        disabled={busy}
        onClick={() => onAddNode?.()}
      >
        {ACTION_LABELS.addNode}
      </Button>
      <Button
        block
        type="primary"
        icon={<CheckOutlined />}
        disabled={!canApprove}
        onClick={() => onApproveScope?.()}
      >
        {ACTION_LABELS.approveScope}
      </Button>
      {approveHint ? (
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          {approveHint}
        </Typography.Text>
      ) : null}
    </Space>
  );

  // 节点级动作：未选中节点时禁用。
  const nodeLevelActions = (
    <Space direction="vertical" style={{ width: "100%" }} size={8}>
      <Button
        block
        icon={<EditOutlined />}
        disabled={nodeDisabled}
        onClick={() => selectedNode && onEditNode?.(selectedNode)}
      >
        {ACTION_LABELS.editNode}
      </Button>
      <Button
        block
        danger
        icon={<DeleteOutlined />}
        disabled={nodeDisabled}
        onClick={() => selectedNode && onDeleteNode?.(selectedNode)}
      >
        {ACTION_LABELS.deleteNode}
      </Button>
    </Space>
  );

  // 细化动作：novice 仅“继续细化”，其余模式区分“停止/建议继续”。
  const refinementActions =
    uiDetailMode === "novice" ? (
      <Button
        block
        icon={<NodeExpandOutlined />}
        disabled={nodeDisabled}
        onClick={() => selectedNode && onExpandNode?.(selectedNode)}
      >
        {ACTION_LABELS.suggestExpansion}
      </Button>
    ) : (
      <Space direction="vertical" style={{ width: "100%" }} size={8}>
        <Button
          block
          icon={<NodeExpandOutlined />}
          disabled={nodeDisabled}
          onClick={() => selectedNode && onExpandNode?.(selectedNode)}
        >
          {ACTION_LABELS.expandNode}
        </Button>
        <Button
          block
          icon={<ApartmentOutlined />}
          disabled={busy}
          onClick={() => onSuggestExpansion?.()}
        >
          {ACTION_LABELS.suggestExpansion}
        </Button>
        <Button
          block
          icon={<PauseCircleOutlined />}
          disabled={busy}
          onClick={() => onStopExpansion?.()}
        >
          {ACTION_LABELS.stopExpansion}
        </Button>
      </Space>
    );

  // standard 及以上展示的边界 / 状态说明区。
  const boundarySection = uiDetailMode !== "novice" && (
    <Card size="small" type="inner" title="边界与状态">
      <Descriptions column={1} size="small">
        <Descriptions.Item label="设计状态">
          {scope ? (
            <Tag>{designStatusLabels[scope.status]}</Tag>
          ) : (
            <Typography.Text type="secondary">—</Typography.Text>
          )}
        </Descriptions.Item>
        <Descriptions.Item label="实现状态">
          <Typography.Text type="secondary">
            {scope?.implementation_status ?? "—"}
          </Typography.Text>
        </Descriptions.Item>
        <Descriptions.Item label="节点说明">
          <Typography.Paragraph
            style={{ marginBottom: 0 }}
            ellipsis={{ rows: 3 }}
          >
            {selectedNode?.description || "—"}
          </Typography.Paragraph>
        </Descriptions.Item>
      </Descriptions>
    </Card>
  );

  // advanced 展示能力 / 契约引用与修订信息。
  const advancedSection = uiDetailMode === "advanced" && (
    <Card size="small" type="inner" title="能力与契约引用">
      <Descriptions column={1} size="small">
        <Descriptions.Item label="能力引用">
          {readRefs(selectedNode?.details, "capability_refs").join("、") || "—"}
        </Descriptions.Item>
        <Descriptions.Item label="契约引用">
          {readRefs(selectedNode?.details, "contract_refs").join("、") || "—"}
        </Descriptions.Item>
        <Descriptions.Item label="设计修订">
          {scope ? `第 ${scope.revision} 版` : "—"}
        </Descriptions.Item>
        <Descriptions.Item label="已实现修订">
          {scope?.implemented_revision != null
            ? `第 ${scope.implemented_revision} 版`
            : "—"}
        </Descriptions.Item>
      </Descriptions>
    </Card>
  );

  return (
    <Card
      size="small"
      title="架构操作"
      style={{ height: "100%", overflowY: "auto" }}
    >
      <Space direction="vertical" style={{ width: "100%" }} size={12}>
        {!selectedNode && (
          <Empty
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            description="选中节点后可扩展、修改或删除"
          />
        )}
        {scopeLevelActions}
        {nodeLevelActions}
        {refinementActions}
        {boundarySection}
        {advancedSection}
      </Space>
    </Card>
  );
}
