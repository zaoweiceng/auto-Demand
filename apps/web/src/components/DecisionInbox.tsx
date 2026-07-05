import { Button, Empty, List, Space, Tag, Typography } from "antd";
import { useMemo } from "react";

import {
  decisionSeverityColors,
  decisionSeverityLabels,
  decisionTypeLabels,
} from "../localization";
import { useWorkspaceStore } from "../store";
import type { DecisionSeverity, UserDecision } from "../types";

interface DecisionInboxProps {
  decisions: UserDecision[];
  loading?: boolean;
  selectedDecisionId?: string;
  onSelectDecision?: (decision: UserDecision) => void;
  onAction?: (decision: UserDecision, action: string) => void;
}

const SEVERITY_RANK: Record<DecisionSeverity, number> = {
  critical: 0,
  warning: 1,
  info: 2,
};

export function DecisionInbox({
  decisions,
  loading,
  selectedDecisionId,
  onSelectDecision,
  onAction,
}: DecisionInboxProps) {
  const uiDetailMode = useWorkspaceStore((state) => state.uiDetailMode);

  const sorted = useMemo(
    () =>
      [...decisions].sort(
        (a, b) => SEVERITY_RANK[a.severity] - SEVERITY_RANK[b.severity],
      ),
    [decisions],
  );

  if (!loading && sorted.length === 0) {
    return (
      <Empty
        image={Empty.PRESENTED_IMAGE_SIMPLE}
        description="暂无待处理事项"
      />
    );
  }

  return (
    <List
      loading={loading}
      dataSource={sorted}
      rowKey={(item) => item.id}
      renderItem={(decision) => {
        const selected = decision.id === selectedDecisionId;
        const primaryAction = decision.available_actions[0];
        return (
          <List.Item
            onClick={() => onSelectDecision?.(decision)}
            style={{
              cursor: onSelectDecision ? "pointer" : "default",
              padding: "10px 12px",
              borderRadius: 8,
              border: selected
                ? "1px solid #2563eb"
                : "1px solid rgba(148, 163, 184, 0.24)",
              background: selected ? "rgba(37, 99, 235, 0.06)" : "transparent",
              marginBottom: 8,
              display: "block",
            }}
          >
            <Space direction="vertical" size={6} style={{ width: "100%" }}>
              <Space size={8} wrap>
                <Tag color={decisionSeverityColors[decision.severity]}>
                  {decisionSeverityLabels[decision.severity]}
                </Tag>
                <Tag>{decisionTypeLabels[decision.decision_type]}</Tag>
                <strong>{decision.title}</strong>
              </Space>

              {uiDetailMode === "novice" ? (
                <>
                  {decision.recommended_action ? (
                    <div style={{ color: "#475569" }}>
                      {decision.recommended_action}
                    </div>
                  ) : null}
                  {primaryAction ? (
                    <Button
                      size="small"
                      type="primary"
                      onClick={(event) => {
                        event.stopPropagation();
                        onAction?.(decision, primaryAction.action);
                      }}
                    >
                      {primaryAction.label}
                    </Button>
                  ) : null}
                </>
              ) : (
                <>
                  {decision.summary ? (
                    <div style={{ color: "#64748b" }}>{decision.summary}</div>
                  ) : null}
                  {decision.recommended_action ? (
                    <div style={{ color: "#475569" }}>
                      <Typography.Text type="secondary">建议：</Typography.Text>
                      {decision.recommended_action}
                    </div>
                  ) : null}
                  <Space size={8} wrap>
                    {decision.available_actions.map((action) => (
                      <Button
                        key={action.action}
                        size="small"
                        onClick={(event) => {
                          event.stopPropagation();
                          onAction?.(decision, action.action);
                        }}
                      >
                        {action.label}
                      </Button>
                    ))}
                  </Space>
                </>
              )}

              {uiDetailMode === "advanced" ? (
                <details>
                  <summary style={{ cursor: "pointer", color: "#94a3b8" }}>
                    来源 {decision.source_kind} / {decision.source_id}
                  </summary>
                  <pre
                    style={{
                      marginTop: 8,
                      maxHeight: 200,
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
          </List.Item>
        );
      }}
    />
  );
}
