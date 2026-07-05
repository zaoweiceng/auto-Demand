import { Button, Card, Empty, Space, Tag, Typography } from "antd";
import type { ReactNode } from "react";

import {
  decisionSeverityColors,
  decisionSeverityLabels,
  decisionTypeLabels,
} from "../localization";
import { useWorkspaceStore } from "../store";
import type {
  DesignScope,
  ExecutionGraphNode,
  ProjectJourney,
  UserDecision,
} from "../types";
import { JourneyStatusCard } from "./JourneyStatusCard";

export type ReviewDetailTarget =
  | { kind: "decision"; decision: UserDecision }
  | { kind: "execution_node"; node: ExecutionGraphNode }
  | { kind: "design_scope"; scope?: DesignScope }
  | { kind: "none" };

interface ReviewDetailPanelProps {
  target: ReviewDetailTarget;
  journey?: ProjectJourney;
  // 注入现有 InspectorPanel 作为 design_scope 的详情。
  inspectorSlot?: ReactNode;
  // 可选：由 App 直接注入 ExecutionNodeDrawer 承载执行节点详情。
  executionDrawerSlot?: ReactNode;
  onDecisionAction?: (decision: UserDecision, action: string) => void;
  // 旅程「推荐动作 / 阻塞原因」触发的操作（如生成实现计划、重试细化）。
  onJourneyAction?: (actionKind: string) => void;
  journeyActionPending?: boolean;
}

const EXECUTION_STATUS_LABELS: Record<ExecutionGraphNode["status"], string> = {
  queued: "排队中",
  running: "执行中",
  auto_recovering: "自动修复中",
  needs_review: "待审阅",
  needs_approval: "待审批",
  blocked: "受阻",
  completed: "已完成",
  failed_terminal: "已失败",
};

const EXECUTION_STATUS_COLORS: Record<ExecutionGraphNode["status"], string> = {
  queued: "default",
  running: "processing",
  auto_recovering: "orange",
  needs_review: "purple",
  needs_approval: "red",
  blocked: "gold",
  completed: "green",
  failed_terminal: "volcano",
};

const EXECUTION_KIND_LABELS: Record<ExecutionGraphNode["kind"], string> = {
  implementation: "组件实现",
  project_action: "项目任务",
  decision: "用户决策",
  system_activity: "系统活动",
};

function DecisionDetail({
  decision,
  onDecisionAction,
}: {
  decision: UserDecision;
  onDecisionAction?: (decision: UserDecision, action: string) => void;
}) {
  const uiDetailMode = useWorkspaceStore((state) => state.uiDetailMode);
  return (
    <Card size="small" title="待处理事项详情">
      <Space direction="vertical" size={12} style={{ width: "100%" }}>
        <Space size={8} wrap>
          <Tag color={decisionSeverityColors[decision.severity]}>
            {decisionSeverityLabels[decision.severity]}
          </Tag>
          <Tag>{decisionTypeLabels[decision.decision_type]}</Tag>
        </Space>
        <Typography.Text strong>{decision.title}</Typography.Text>
        {decision.summary ? (
          <Typography.Paragraph style={{ marginBottom: 0 }}>
            {decision.summary}
          </Typography.Paragraph>
        ) : null}
        {decision.recommended_action ? (
          <div style={{ color: "#475569" }}>
            <Typography.Text type="secondary">建议：</Typography.Text>
            {decision.recommended_action}
          </div>
        ) : null}
        <Space size={8} wrap>
          {decision.available_actions.map((action, index) => (
            <Button
              key={action.action}
              size="small"
              type={index === 0 ? "primary" : "default"}
              onClick={() => onDecisionAction?.(decision, action.action)}
            >
              {action.label}
            </Button>
          ))}
        </Space>
        {uiDetailMode === "advanced" ? (
          <details>
            <summary style={{ cursor: "pointer", color: "#94a3b8" }}>
              来源 {decision.source_kind} / {decision.source_id}
            </summary>
            <pre
              style={{
                marginTop: 8,
                maxHeight: 240,
                overflow: "auto",
                background: "rgba(148, 163, 184, 0.12)",
                padding: 8,
                borderRadius: 6,
                fontSize: 12,
              }}
            >
              {JSON.stringify(decision.detail_ref, null, 2)}
            </pre>
          </details>
        ) : null}
      </Space>
    </Card>
  );
}

function ExecutionNodeSummary({
  node,
  executionDrawerSlot,
}: {
  node: ExecutionGraphNode;
  executionDrawerSlot?: ReactNode;
}) {
  return (
    <Card size="small" title="执行节点摘要">
      <Space direction="vertical" size={12} style={{ width: "100%" }}>
        <Space size={8} wrap>
          <Tag color={EXECUTION_STATUS_COLORS[node.status]}>
            {EXECUTION_STATUS_LABELS[node.status]}
          </Tag>
          <Tag>{EXECUTION_KIND_LABELS[node.kind]}</Tag>
        </Space>
        <Typography.Text strong>{node.title}</Typography.Text>
        {node.summary ? (
          <Typography.Paragraph style={{ marginBottom: 0 }}>
            {node.summary}
          </Typography.Paragraph>
        ) : null}
        {node.block_reason ? (
          <div>
            <Typography.Text type="secondary">受阻原因：</Typography.Text>
            <Typography.Text type="danger">{node.block_reason}</Typography.Text>
          </div>
        ) : null}
        <Typography.Text type="secondary" style={{ fontSize: 12 }}>
          在右侧抽屉中查看该节点的执行、计划、审批与日志详情。
        </Typography.Text>
        {executionDrawerSlot}
      </Space>
    </Card>
  );
}

export function ReviewDetailPanel({
  target,
  journey,
  inspectorSlot,
  executionDrawerSlot,
  onDecisionAction,
  onJourneyAction,
  journeyActionPending,
}: ReviewDetailPanelProps) {
  if (target.kind === "decision") {
    return (
      <DecisionDetail
        decision={target.decision}
        onDecisionAction={onDecisionAction}
      />
    );
  }

  if (target.kind === "execution_node") {
    return (
      <ExecutionNodeSummary
        node={target.node}
        executionDrawerSlot={executionDrawerSlot}
      />
    );
  }

  if (target.kind === "design_scope") {
    if (inspectorSlot) return <>{inspectorSlot}</>;
    return (
      <Empty
        image={Empty.PRESENTED_IMAGE_SIMPLE}
        description="选择设计层级后查看详情"
      />
    );
  }

  // kind === "none"：默认展示旅程概览。
  return (
    <JourneyStatusCard
      journey={journey}
      onJourneyAction={onJourneyAction}
      actionPending={journeyActionPending}
    />
  );
}
