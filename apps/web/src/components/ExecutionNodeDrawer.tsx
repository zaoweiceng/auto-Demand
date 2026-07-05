import { Drawer, Empty, Progress, Tabs, Tag, Typography } from "antd";
import { useMemo, type ReactNode } from "react";

import { useWorkspaceStore } from "../store";
import type {
  DecisionSeverity,
  ExecutionGraphNode,
  ExecutionNodeStatus,
} from "../types";

interface ExecutionNodeDrawerProps {
  node?: ExecutionGraphNode;
  open: boolean;
  onClose?: () => void;
  // 由外部注入 <ExecutionPanel .../>，实现「执行情况」tab 的降级复用
  executionPanelSlot?: ReactNode;
}

const STATUS_COLORS: Record<ExecutionNodeStatus, string> = {
  queued: "#94a3b8",
  running: "#2563eb",
  auto_recovering: "#f97316",
  needs_review: "#7c3aed",
  needs_approval: "#dc2626",
  blocked: "#eab308",
  completed: "#16a34a",
  failed_terminal: "#991b1b",
};

const STATUS_LABELS: Record<ExecutionNodeStatus, string> = {
  queued: "排队中",
  running: "执行中",
  auto_recovering: "自动修复中",
  needs_review: "待审阅",
  needs_approval: "待审批",
  blocked: "受阻",
  completed: "已完成",
  failed_terminal: "已失败",
};

const KIND_LABELS: Record<ExecutionGraphNode["kind"], string> = {
  implementation: "组件实现",
  project_action: "项目任务",
  decision: "用户决策",
  system_activity: "系统活动",
};

const SEVERITY_COLORS: Record<DecisionSeverity, string> = {
  info: "blue",
  warning: "orange",
  critical: "red",
};

const SEVERITY_LABELS: Record<DecisionSeverity, string> = {
  info: "提示",
  warning: "警告",
  critical: "严重",
};

const { Text, Paragraph } = Typography;

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div style={{ marginBottom: 12 }}>
      <Text type="secondary" style={{ fontSize: 12 }}>
        {label}
      </Text>
      <div style={{ marginTop: 2 }}>{children}</div>
    </div>
  );
}

function ExecutionTab({
  node,
  executionPanelSlot,
}: {
  node: ExecutionGraphNode;
  executionPanelSlot?: ReactNode;
}) {
  return (
    <div>
      <Field label="状态">
        <Tag color={STATUS_COLORS[node.status]}>
          {STATUS_LABELS[node.status]}
        </Tag>
        <Tag>{KIND_LABELS[node.kind]}</Tag>
      </Field>
      <Field label="阶段">
        <Text>{node.stage || "-"}</Text>
      </Field>
      {typeof node.progress === "number" ? (
        <Field label="进度">
          <Progress
            percent={Math.round(node.progress * (node.progress <= 1 ? 100 : 1))}
            size="small"
            status={node.status === "failed_terminal" ? "exception" : undefined}
          />
        </Field>
      ) : null}
      {node.summary ? (
        <Field label="概述">
          <Paragraph style={{ marginBottom: 0 }}>{node.summary}</Paragraph>
        </Field>
      ) : null}
      {node.readiness ? (
        <Field label="就绪度">
          <Text>{node.readiness}</Text>
        </Field>
      ) : null}
      {node.block_reason ? (
        <Field label="受阻原因">
          <Text type="danger">{node.block_reason}</Text>
        </Field>
      ) : null}
      {executionPanelSlot ? (
        <div style={{ marginTop: 12 }}>{executionPanelSlot}</div>
      ) : null}
    </div>
  );
}

function PlanTab({ node }: { node: ExecutionGraphNode }) {
  const detail = node.detail_ref ?? {};
  const planLike =
    detail.plan ??
    detail.plan_summary ??
    detail.summary ??
    detail.title;
  if (planLike === undefined || planLike === null) {
    return <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无计划信息" />;
  }
  return (
    <div>
      <Field label="计划信息">
        <pre
          style={{
            margin: 0,
            maxHeight: 320,
            overflow: "auto",
            background: "rgba(148, 163, 184, 0.12)",
            padding: 8,
            borderRadius: 6,
            fontSize: 12,
          }}
        >
          {typeof planLike === "string"
            ? planLike
            : JSON.stringify(planLike, null, 2)}
        </pre>
      </Field>
    </div>
  );
}

function ApprovalTab({ node }: { node: ExecutionGraphNode }) {
  const needsAttention =
    node.status === "needs_review" || node.status === "needs_approval";
  if (!needsAttention) {
    return (
      <Empty
        image={Empty.PRESENTED_IMAGE_SIMPLE}
        description="当前无需人工介入"
      />
    );
  }
  const reason =
    (typeof node.detail_ref?.reason === "string" && node.detail_ref.reason) ||
    node.block_reason ||
    node.summary;
  return (
    <div>
      <Field label="事项">
        <Text strong>{node.title}</Text>
      </Field>
      <Field label="类型">
        <Tag color={STATUS_COLORS[node.status]}>
          {STATUS_LABELS[node.status]}
        </Tag>
      </Field>
      <Field label="严重度">
        <Tag color={SEVERITY_COLORS[node.severity]}>
          {SEVERITY_LABELS[node.severity]}
        </Tag>
      </Field>
      {reason ? (
        <Field label="原因">
          <Paragraph style={{ marginBottom: 0 }}>{reason}</Paragraph>
        </Field>
      ) : null}
    </div>
  );
}

function RepairTab({ node }: { node: ExecutionGraphNode }) {
  return (
    <div>
      {node.status === "auto_recovering" ? (
        <Paragraph type="warning">
          系统正在自动修复，无需介入。
        </Paragraph>
      ) : null}
      <Field label="类型">
        <Text>{KIND_LABELS[node.kind]}</Text>
      </Field>
      <Field label="阶段">
        <Text>{node.stage || "-"}</Text>
      </Field>
      <Field label="状态">
        <Tag color={STATUS_COLORS[node.status]}>
          {STATUS_LABELS[node.status]}
        </Tag>
      </Field>
      {node.block_reason ? (
        <Field label="受阻 / 失败原因">
          <Text type="danger">{node.block_reason}</Text>
        </Field>
      ) : null}
    </div>
  );
}

function LogsTab({ node }: { node: ExecutionGraphNode }) {
  return (
    <pre
      style={{
        margin: 0,
        maxHeight: 480,
        overflow: "auto",
        background: "rgba(148, 163, 184, 0.12)",
        padding: 8,
        borderRadius: 6,
        fontSize: 12,
      }}
    >
      {JSON.stringify(node.detail_ref, null, 2)}
    </pre>
  );
}

export function ExecutionNodeDrawer({
  node,
  open,
  onClose,
  executionPanelSlot,
}: ExecutionNodeDrawerProps) {
  const uiDetailMode = useWorkspaceStore((state) => state.uiDetailMode);

  const items = useMemo(() => {
    if (!node) return [];
    const executionTab = {
      key: "execution",
      label: "执行情况",
      children: (
        <ExecutionTab node={node} executionPanelSlot={executionPanelSlot} />
      ),
    };
    const planTab = {
      key: "plan",
      label: "计划",
      children: <PlanTab node={node} />,
    };
    const approvalTab = {
      key: "approval",
      label: "审批 / 审阅",
      children: <ApprovalTab node={node} />,
    };
    const repairTab = {
      key: "repair",
      label: "修复与升级",
      children: <RepairTab node={node} />,
    };
    const logsTab = {
      key: "logs",
      label: "原始日志",
      children: <LogsTab node={node} />,
    };

    // 三级模式控制可见 tab
    if (uiDetailMode === "novice") {
      return [executionTab, approvalTab];
    }
    if (uiDetailMode === "standard") {
      return [executionTab, planTab, approvalTab, repairTab];
    }
    return [executionTab, planTab, approvalTab, repairTab, logsTab];
  }, [node, executionPanelSlot, uiDetailMode]);

  return (
    <Drawer
      open={open}
      onClose={onClose}
      placement="right"
      width={480}
      title={
        node ? (
          <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
            <Tag color={STATUS_COLORS[node.status]}>
              {STATUS_LABELS[node.status]}
            </Tag>
            <span>{node.title}</span>
          </div>
        ) : (
          "执行节点详情"
        )
      }
      destroyOnClose
    >
      {node ? (
        <Tabs items={items} />
      ) : (
        <Empty
          image={Empty.PRESENTED_IMAGE_SIMPLE}
          description="请选择一个执行节点"
        />
      )}
    </Drawer>
  );
}
