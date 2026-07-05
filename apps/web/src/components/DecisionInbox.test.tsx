import { render, screen, fireEvent, cleanup } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { DecisionInbox } from "./DecisionInbox";
import { useWorkspaceStore } from "../store";
import type { UserDecision } from "../types";

const decisions: UserDecision[] = [
  {
    id: "d-info",
    decision_type: "design_review",
    title: "根架构待审阅",
    summary: "root scope 已达到结构稳定，请审阅",
    severity: "info",
    source_kind: "scope",
    source_id: "scope-1",
    recommended_action: "确认后继续细化",
    available_actions: [
      { action: "approve", label: "确认" },
      { action: "refine", label: "继续细化" },
    ],
    requires_user_input: true,
    detail_ref: { scope_id: "scope-1" },
  },
  {
    id: "d-critical",
    decision_type: "command_approval",
    title: "高风险命令待审批",
    summary: "数据库迁移命令需要审批",
    severity: "critical",
    source_kind: "implementation",
    source_id: "run-1",
    recommended_action: "审批或改为更保守方案",
    available_actions: [{ action: "approve", label: "批准" }],
    requires_user_input: true,
    detail_ref: { approval_id: "app-1" },
  },
];

describe("DecisionInbox", () => {
  beforeEach(() => {
    useWorkspaceStore.setState({ uiDetailMode: "standard" });
  });
  afterEach(() => cleanup());

  it("shows empty state when no decisions", () => {
    render(<DecisionInbox decisions={[]} />);
    expect(screen.getByText("暂无待处理事项")).toBeInTheDocument();
  });

  it("sorts critical decisions before info", () => {
    render(<DecisionInbox decisions={decisions} />);
    const titles = screen
      .getAllByText(/待审批|待审阅/)
      .map((node) => node.textContent);
    expect(titles[0]).toContain("高风险命令待审批");
  });

  it("fires onSelectDecision when a row is clicked", () => {
    const onSelect = vi.fn();
    render(<DecisionInbox decisions={decisions} onSelectDecision={onSelect} />);
    fireEvent.click(screen.getByText("高风险命令待审批"));
    expect(onSelect).toHaveBeenCalledWith(
      expect.objectContaining({ id: "d-critical" }),
    );
  });

  it("novice mode shows only the primary action button", () => {
    useWorkspaceStore.setState({ uiDetailMode: "novice" });
    render(<DecisionInbox decisions={[decisions[0]]} />);
    // antd inserts a space between two CJK button chars ("确 认")
    expect(
      screen.getByRole("button", { name: /确\s*认/ }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /继续细化/ }),
    ).not.toBeInTheDocument();
  });
});
