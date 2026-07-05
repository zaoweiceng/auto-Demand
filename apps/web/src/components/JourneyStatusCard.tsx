import { Button, Card, Descriptions, Empty, Space, Tag, Typography } from "antd";

import {
  designReadinessLabels,
  executionAutonomyLabels,
  implementationReadinessLabels,
  journeyStageLabels,
  projectReadinessLabels,
} from "../localization";
import { useWorkspaceStore } from "../store";
import type { JourneyBlockingReason, ProjectJourney } from "../types";

interface JourneyStatusCardProps {
  journey?: ProjectJourney;
  // 触发旅程推荐动作 / 阻塞项处理（action_kind，如 preview_implementation、retry_expansion）。
  onJourneyAction?: (actionKind: string) => void;
  actionPending?: boolean;
}

// 阻塞原因的 code → 可执行动作（若该阻塞可就地处理）。
const BLOCKING_ACTIONS: Record<string, { actionKind: string; label: string }> = {
  design_expansion_failed: { actionKind: "retry_expansion", label: "重试细化" },
};

function stageSuggestion(journey: ProjectJourney): string {
  const action = journey.recommended_actions[0];
  if (action?.title) return action.title;
  const novice = journey.mode_hints["novice_summary"];
  if (typeof novice === "string" && novice.trim()) return novice;
  return "暂无系统建议";
}

function BlockingReasonItem({
  reason,
  onJourneyAction,
  actionPending,
}: {
  reason: JourneyBlockingReason;
  onJourneyAction?: (actionKind: string) => void;
  actionPending?: boolean;
}) {
  const action = BLOCKING_ACTIONS[reason.code];
  return (
    <div
      style={{
        padding: "8px 12px",
        borderRadius: 8,
        border: reason.requires_user_input
          ? "1px solid #f59e0b"
          : "1px solid rgba(148, 163, 184, 0.3)",
        background: reason.requires_user_input
          ? "rgba(245, 158, 11, 0.08)"
          : "transparent",
      }}
    >
      <Space size={8}>
        <strong>{reason.title}</strong>
        {reason.requires_user_input ? (
          <Tag color="gold">需你处理</Tag>
        ) : null}
      </Space>
      {reason.detail ? (
        <div style={{ color: "#64748b", marginTop: 4 }}>{reason.detail}</div>
      ) : null}
      {reason.auto_actions.length > 0 ? (
        <div style={{ marginTop: 6 }}>
          <span style={{ color: "#94a3b8", marginRight: 6 }}>已自动采取：</span>
          <Space size={4} wrap>
            {reason.auto_actions.map((action, index) => (
              <Tag key={`${reason.code}-${index}`} color="blue">
                {action}
              </Tag>
            ))}
          </Space>
        </div>
      ) : null}
      {(action || reason.dismissible) && onJourneyAction ? (
        <div style={{ marginTop: 8 }}>
          <Space size={8}>
            {action ? (
              <Button
                size="small"
                loading={actionPending}
                onClick={() => onJourneyAction(action.actionKind)}
              >
                {action.label}
              </Button>
            ) : null}
            {reason.dismissible ? (
              <Button
                size="small"
                type="text"
                loading={actionPending}
                onClick={() => onJourneyAction(`dismiss:${reason.code}`)}
              >
                忽略此提示
              </Button>
            ) : null}
          </Space>
        </div>
      ) : null}
    </div>
  );
}

export function JourneyStatusCard({
  journey,
  onJourneyAction,
  actionPending,
}: JourneyStatusCardProps) {
  const uiDetailMode = useWorkspaceStore((state) => state.uiDetailMode);

  if (!journey) {
    return (
      <Card size="small" title="旅程状态">
        <Empty
          image={Empty.PRESENTED_IMAGE_SIMPLE}
          description="选择项目后查看旅程状态"
        />
      </Card>
    );
  }

  const suggestion = stageSuggestion(journey);
  const pendingCount = journey.pending_decisions.length;
  const primaryAction = journey.recommended_actions[0];

  if (uiDetailMode === "novice") {
    return (
      <Card size="small" title="当前进展">
        <Space direction="vertical" size={8} style={{ width: "100%" }}>
          <div>
            当前阶段：<Tag color="geekblue">{journeyStageLabels[journey.stage]}</Tag>
          </div>
          <div style={{ color: "#475569" }}>建议：{suggestion}</div>
          {primaryAction && onJourneyAction ? (
            <Button
              type="primary"
              loading={actionPending}
              onClick={() => onJourneyAction(primaryAction.action_kind)}
            >
              {primaryAction.title}
            </Button>
          ) : null}
          <div>
            待处理事项：<Tag color={pendingCount > 0 ? "gold" : "default"}>{pendingCount}</Tag>
          </div>
        </Space>
      </Card>
    );
  }

  return (
    <Card size="small" title="旅程状态">
      <Space direction="vertical" size={12} style={{ width: "100%" }}>
        <Descriptions column={1} size="small" bordered>
          <Descriptions.Item label="项目就绪度">
            {projectReadinessLabels[journey.readiness.project_readiness]}
          </Descriptions.Item>
          <Descriptions.Item label="设计就绪度">
            {designReadinessLabels[journey.readiness.design_readiness]}
          </Descriptions.Item>
          <Descriptions.Item label="实现就绪度">
            {implementationReadinessLabels[journey.readiness.implementation_readiness]}
          </Descriptions.Item>
          <Descriptions.Item label="执行自主度">
            {executionAutonomyLabels[journey.readiness.execution_autonomy]}
          </Descriptions.Item>
        </Descriptions>

        <div>
          <Typography.Text strong>阻塞原因</Typography.Text>
          {journey.blocking_reasons.length === 0 ? (
            <div style={{ color: "#94a3b8", marginTop: 4 }}>暂无阻塞</div>
          ) : (
            <Space direction="vertical" size={8} style={{ width: "100%", marginTop: 6 }}>
              {journey.blocking_reasons.map((reason) => (
                <BlockingReasonItem
                  key={reason.code}
                  reason={reason}
                  onJourneyAction={onJourneyAction}
                  actionPending={actionPending}
                />
              ))}
            </Space>
          )}
        </div>

        <div>
          <Typography.Text strong>推荐动作</Typography.Text>
          {journey.recommended_actions.length === 0 ? (
            <div style={{ color: "#94a3b8", marginTop: 4 }}>暂无推荐动作</div>
          ) : (
            <Space direction="vertical" size={8} style={{ width: "100%", marginTop: 6 }}>
              {journey.recommended_actions.map((action, index) => (
                <div key={`${action.action_kind}-${index}`}>
                  <strong>{action.title}</strong>
                  {action.description ? (
                    <div style={{ color: "#64748b" }}>{action.description}</div>
                  ) : null}
                  {onJourneyAction ? (
                    <div style={{ marginTop: 6 }}>
                      <Button
                        type={index === 0 ? "primary" : "default"}
                        size="small"
                        loading={actionPending}
                        onClick={() => onJourneyAction(action.action_kind)}
                      >
                        {action.title}
                      </Button>
                    </div>
                  ) : null}
                </div>
              ))}
            </Space>
          )}
        </div>

        {uiDetailMode === "advanced" ? (
          <details>
            <summary style={{ cursor: "pointer", color: "#64748b" }}>
              模式提示（mode_hints）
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
              {JSON.stringify(journey.mode_hints, null, 2)}
            </pre>
          </details>
        ) : null}
      </Space>
    </Card>
  );
}
