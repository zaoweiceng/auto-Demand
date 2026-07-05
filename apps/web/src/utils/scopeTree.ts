import type { DesignScope } from "../types";

export type ScopeTreeItem = DesignScope & {
  treeDepth: number;
};

function displayParentId(scope: DesignScope): string | undefined {
  if (
    scope.display_parent_scope_id !== undefined ||
    scope.display_depth !== undefined
  ) {
    return scope.display_parent_scope_id;
  }
  return scope.parent_scope_id;
}

export function buildScopeTree(scopes: DesignScope[]): ScopeTreeItem[] {
  const scopeIds = new Set(scopes.map((scope) => scope.id));
  const children = new Map<string | undefined, DesignScope[]>();
  scopes.forEach((scope) => {
    const parentId = displayParentId(scope);
    const key = parentId && scopeIds.has(parentId) ? parentId : undefined;
    children.set(key, [...(children.get(key) ?? []), scope]);
  });

  const result: ScopeTreeItem[] = [];
  const visited = new Set<string>();

  const appendBranch = (parentId: string | undefined, treeDepth: number) => {
    for (const scope of children.get(parentId) ?? []) {
      if (visited.has(scope.id)) continue;
      visited.add(scope.id);
      result.push({ ...scope, treeDepth });
      appendBranch(scope.id, treeDepth + 1);
    }
  };

  appendBranch(undefined, 0);
  scopes.forEach((scope) => {
    if (!visited.has(scope.id)) {
      result.push({ ...scope, treeDepth: scope.display_depth ?? scope.depth });
    }
  });
  return result;
}

export function visibleScopeTree(
  scopes: DesignScope[],
  collapsedScopeIds: Set<string>,
): ScopeTreeItem[] {
  const scopeById = new Map(scopes.map((scope) => [scope.id, scope]));
  return buildScopeTree(scopes).filter((scope) => {
    let item: DesignScope | undefined = scope;
    // display_parent_scope_id 可能因异常的重挂载数据形成环（如两个 scope 互指对方为
    // 展示父级），必须用 visited 记录已访问节点，避免父链遍历陷入死循环卡死主线程。
    const visited = new Set<string>();
    while (item) {
      if (visited.has(item.id)) return true;
      visited.add(item.id);
      const parentId = displayParentId(item);
      if (!parentId) return true;
      if (collapsedScopeIds.has(parentId)) return false;
      item = scopeById.get(parentId);
    }
    return true;
  });
}
