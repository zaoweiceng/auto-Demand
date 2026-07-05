import { describe, expect, it } from "vitest";

import type { DesignScope } from "../types";
import { buildScopeTree, visibleScopeTree } from "./scopeTree";

function scope(
  id: string,
  name: string,
  displayParent: string | undefined,
  depth: number,
): DesignScope {
  return {
    id,
    project_id: "project",
    parent_scope_id: displayParent,
    display_parent_scope_id: displayParent,
    source_node_id: undefined,
    name,
    depth,
    display_depth: depth,
    status: "approved",
    revision: 1,
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
  };
}

describe("scope tree", () => {
  it("keeps grandchildren directly under their display parent", () => {
    const tree = buildScopeTree([
      scope("root", "记账助手", undefined, 0),
      scope("home", "首页模块", "presentation", 2),
      scope("presentation", "表示层", "root", 1),
      scope("accounting", "记账页面模块", "presentation", 2),
      scope("records", "收支列表", "home", 3),
    ]);

    expect(tree.map((item) => [item.name, item.treeDepth])).toEqual([
      ["记账助手", 0],
      ["表示层", 1],
      ["首页模块", 2],
      ["收支列表", 3],
      ["记账页面模块", 2],
    ]);
  });

  it("hides descendants of collapsed scopes without removing siblings", () => {
    const scopes = [
      scope("root", "项目", undefined, 0),
      scope("frontend", "前端层", "root", 1),
      scope("page", "页面", "frontend", 2),
      scope("backend", "服务层", "root", 1),
    ];

    expect(
      visibleScopeTree(scopes, new Set(["frontend"])).map((item) => item.name),
    ).toEqual(["项目", "前端层", "服务层"]);
  });

  it("不会因展示父链存在环形数据而死循环", () => {
    // 模拟异常重挂载：两个 scope 互指对方为展示父级，形成父链环。
    const scopes = [
      scope("root", "项目", undefined, 0),
      scope("a", "节点A", "b", 3),
      scope("b", "节点B", "a", 3),
    ];

    // 若父链遍历未做 visited 保护，此调用会永远卡住；能返回即视为通过。
    const visible = visibleScopeTree(scopes, new Set());
    expect(visible.map((item) => item.name).sort()).toEqual(
      ["节点A", "节点B", "项目"],
    );
  });
});
