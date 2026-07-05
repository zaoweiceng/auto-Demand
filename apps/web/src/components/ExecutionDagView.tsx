import {
  Background,
  Controls,
  MiniMap,
  Panel,
  ReactFlow,
  useEdgesState,
  useNodesState,
  type Edge,
  type Node,
  type NodeMouseHandler,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { Empty, Segmented, Spin, Tag } from "antd";
import { useEffect, useMemo, useState, type ReactNode } from "react";

import type {
  DesignScope,
  ExecutionEdgeKind,
  ExecutionGraph,
  ExecutionGraphEdge,
  ExecutionGraphNode,
  ExecutionNodeStatus,
} from "../types";
import { layoutGraph } from "../utils/layout";

export type DagFilter =
  | "all"
  | "critical_path"
  | "my_decisions"
  | "blocked"
  | "current_scope";

interface ExecutionDagViewProps {
  graph?: ExecutionGraph;
  scopes?: DesignScope[];
  loading?: boolean;
  selectedNodeId?: string;
  currentScopeId?: string;
  onSelectNode?: (node: ExecutionGraphNode) => void;
}

// 节点状态配色（背景 / 描边 / 文本）
const STATUS_COLORS: Record<ExecutionNodeStatus, string> = {
  queued: "#94a3b8", // 灰
  running: "#2563eb", // 蓝
  auto_recovering: "#f97316", // 橙
  needs_review: "#7c3aed", // 紫
  needs_approval: "#dc2626", // 红
  blocked: "#eab308", // 黄
  completed: "#16a34a", // 绿
  failed_terminal: "#991b1b", // 深红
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
  implementation: "实现",
  project_action: "项目任务",
  decision: "决策",
  system_activity: "系统活动",
};

const FILTER_OPTIONS: Array<{ label: string; value: DagFilter }> = [
  { label: "全部", value: "all" },
  { label: "关键路径", value: "critical_path" },
  { label: "我的决策", value: "my_decisions" },
  { label: "受阻", value: "blocked" },
  { label: "当前范围", value: "current_scope" },
];

// 边样式按 kind 区分
const EDGE_STYLES: Record<
  ExecutionEdgeKind,
  { style: React.CSSProperties; animated: boolean }
> = {
  depends_on: {
    style: { stroke: "#64748b", strokeWidth: 1.5 },
    animated: false,
  },
  upgraded_to: {
    style: { stroke: "#7c3aed", strokeWidth: 3, strokeDasharray: "8 4" },
    animated: true,
  },
  blocked_by_decision: {
    style: { stroke: "#dc2626", strokeWidth: 2, strokeDasharray: "2 3" },
    animated: false,
  },
  spawned_by_system: {
    style: { stroke: "#cbd5e1", strokeWidth: 1.5, strokeDasharray: "4 4" },
    animated: false,
  },
};

const NODE_WIDTH = 210;
const CLUSTER_WIDTH = 230;

const STATUS_PRIORITY: ExecutionNodeStatus[] = [
  "failed_terminal",
  "needs_approval",
  "blocked",
  "auto_recovering",
  "needs_review",
  "running",
  "queued",
  "completed",
];

function withAlpha(hex: string, alpha: string): string {
  return `${hex}${alpha}`;
}

function summarizeStatuses(
  nodes: ExecutionGraphNode[],
): Array<[ExecutionNodeStatus, number]> {
  const counts = new Map<ExecutionNodeStatus, number>();
  for (const node of nodes) {
    counts.set(node.status, (counts.get(node.status) ?? 0) + 1);
  }
  return STATUS_PRIORITY.filter((status) => counts.has(status)).map((status) => [
    status,
    counts.get(status) ?? 0,
  ]);
}

function headStatus(nodes: ExecutionGraphNode[]): ExecutionNodeStatus {
  for (const status of STATUS_PRIORITY) {
    if (nodes.some((node) => node.status === status)) return status;
  }
  return "queued";
}

function leafNodeLabel(node: ExecutionGraphNode): ReactNode {
  const color = STATUS_COLORS[node.status];
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 4, textAlign: "left" }}>
      <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
        <Tag color={color} style={{ marginInlineEnd: 0, fontSize: 11, lineHeight: "16px" }}>
          {STATUS_LABELS[node.status]}
        </Tag>
        <span style={{ fontSize: 11, color: "#94a3b8" }}>{KIND_LABELS[node.kind]}</span>
      </div>
      <strong style={{ fontSize: 13, color: "#0f172a" }}>{node.title}</strong>
      {node.summary ? (
        <span
          style={{
            fontSize: 11,
            color: "#64748b",
            overflow: "hidden",
            textOverflow: "ellipsis",
            display: "-webkit-box",
            WebkitLineClamp: 2,
            WebkitBoxOrient: "vertical",
          }}
        >
          {node.summary}
        </span>
      ) : null}
    </div>
  );
}

function clusterLabel(
  title: string,
  total: number,
  members: ExecutionGraphNode[],
  expanded: boolean,
  childClusterCount: number,
): ReactNode {
  const summary = summarizeStatuses(members);
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 6, textAlign: "left" }}>
      <div style={{ display: "flex", gap: 6, alignItems: "center" }}>
        <span style={{ fontSize: 12, color: "#64748b" }}>{expanded ? "▾" : "▸"}</span>
        <strong style={{ fontSize: 13, color: "#0f172a" }}>{title}</strong>
        <span style={{ fontSize: 11, color: "#94a3b8" }}>({total})</span>
      </div>
      <div style={{ display: "flex", gap: 4, flexWrap: "wrap" }}>
        {summary.map(([status, count]) => (
          <Tag
            key={status}
            color={STATUS_COLORS[status]}
            style={{ marginInlineEnd: 0, fontSize: 11, lineHeight: "16px" }}
          >
            {STATUS_LABELS[status]} {count}
          </Tag>
        ))}
      </div>
      <span style={{ fontSize: 11, color: "#94a3b8" }}>
        {expanded
          ? `点击折叠${childClusterCount > 0 ? `（含 ${childClusterCount} 个子分组）` : ""}`
          : childClusterCount > 0
            ? `点击展开（${childClusterCount} 个子分组）`
            : "点击展开查看子任务"}
      </span>
    </div>
  );
}

function buildLeafNode(node: ExecutionGraphNode, selected: boolean): Node {
  const color = STATUS_COLORS[node.status];
  return {
    id: node.id,
    position: { x: 0, y: 0 },
    data: { label: leafNodeLabel(node), kind: "leaf" },
    style: {
      width: NODE_WIDTH,
      padding: 10,
      borderRadius: 10,
      background: withAlpha(color, "14"),
      border: `${selected ? 3 : 1.5}px solid ${color}`,
      boxShadow: selected ? `0 0 0 3px ${withAlpha(color, "33")}` : undefined,
      textAlign: "left",
    },
  };
}

function buildClusterNode(
  clusterId: string,
  title: string,
  members: ExecutionGraphNode[],
  expanded: boolean,
  childClusterCount: number,
): Node {
  const color = STATUS_COLORS[headStatus(members)];
  return {
    id: clusterId,
    position: { x: 0, y: 0 },
    data: {
      label: clusterLabel(title, members.length, members, expanded, childClusterCount),
      kind: "cluster",
      clusterId,
    },
    style: {
      width: CLUSTER_WIDTH,
      padding: 10,
      borderRadius: 12,
      background: expanded ? withAlpha(color, "08") : withAlpha(color, "0d"),
      border: `2px ${expanded ? "solid" : "dashed"} ${color}`,
      textAlign: "left",
    },
  };
}

function buildFlowEdge(edge: ExecutionGraphEdge): Edge {
  const config = EDGE_STYLES[edge.kind];
  return {
    id: `${edge.source}->${edge.target}:${edge.kind}`,
    source: edge.source,
    target: edge.target,
    type: "smoothstep",
    style: config.style,
    animated: config.animated,
  };
}

function filterNodes(
  graph: ExecutionGraph,
  filter: DagFilter,
  currentScopeId?: string,
): { nodes: ExecutionGraphNode[]; edges: ExecutionGraphEdge[] } {
  let keptIds: Set<string>;
  switch (filter) {
    case "my_decisions":
      keptIds = new Set(
        graph.nodes
          .filter(
            (node) =>
              node.kind === "decision" ||
              node.status === "needs_review" ||
              node.status === "needs_approval",
          )
          .map((node) => node.id),
      );
      break;
    case "blocked":
      keptIds = new Set(
        graph.nodes
          .filter(
            (node) =>
              node.status === "blocked" ||
              node.status === "failed_terminal" ||
              node.status === "auto_recovering",
          )
          .map((node) => node.id),
      );
      break;
    case "critical_path": {
      const onDependency = new Set<string>();
      graph.edges.forEach((edge) => {
        if (edge.kind === "depends_on") {
          onDependency.add(edge.source);
          onDependency.add(edge.target);
        }
      });
      keptIds = new Set(
        graph.nodes
          .filter(
            (node) =>
              node.status !== "completed" &&
              (onDependency.has(node.id) ||
                node.status === "blocked" ||
                node.status === "running"),
          )
          .map((node) => node.id),
      );
      break;
    }
    case "current_scope": {
      const base = new Set(
        graph.nodes
          .filter((node) => currentScopeId && node.scope_id === currentScopeId)
          .map((node) => node.id),
      );
      const withNeighbors = new Set(base);
      graph.edges.forEach((edge) => {
        if (base.has(edge.source)) withNeighbors.add(edge.target);
        if (base.has(edge.target)) withNeighbors.add(edge.source);
      });
      keptIds = withNeighbors;
      break;
    }
    case "all":
    default:
      keptIds = new Set(graph.nodes.map((node) => node.id));
      break;
  }
  const nodes = graph.nodes.filter((node) => keptIds.has(node.id));
  const edges = graph.edges.filter(
    (edge) => keptIds.has(edge.source) && keptIds.has(edge.target),
  );
  return { nodes, edges };
}

// ── 层级聚类树 ──
// 每个 scope 对应一个聚类。节点归到其 scope_id 对应的聚类；聚类沿 scope 父链形成树。
// 折叠态只显示顶层聚类；展开某聚类后，它仍作为父容器节点显示（可再次点击折叠），
// 其下方显示：直接挂在该 scope 上的任务 + 子 scope 聚类（默认折叠），实现逐层下钻。
interface ClusterTreeNode {
  clusterId: string; // `scope:<id>` 或 `kind:<kind>`
  scopeId?: string;
  title: string;
  directNodes: ExecutionGraphNode[]; // 直接归属该 scope 的执行节点
  descendantNodes: ExecutionGraphNode[]; // 该聚类及所有后代的节点（用于折叠态摘要/计数）
  childClusterIds: string[];
  parentClusterId?: string;
}

function buildClusterTree(
  nodes: ExecutionGraphNode[],
  scopeById: Map<string, DesignScope>,
): Map<string, ClusterTreeNode> {
  const tree = new Map<string, ClusterTreeNode>();

  // scope 父链若存在环形数据（display/parent 互指），递归建树会无限展开卡死主线程；
  // 用 inProgress 记录当前递归栈上的 scope，遇到回边即断开父链，避免死循环。
  const inProgress = new Set<string>();
  const ensureScopeCluster = (scope: DesignScope): string => {
    const clusterId = `scope:${scope.id}`;
    if (tree.has(clusterId)) return clusterId;
    inProgress.add(scope.id);
    const parentId = scope.parent_scope_id ?? scope.display_parent_scope_id ?? undefined;
    const parentScope =
      parentId && !inProgress.has(parentId) ? scopeById.get(parentId) : undefined;
    const parentClusterId = parentScope ? ensureScopeCluster(parentScope) : undefined;
    inProgress.delete(scope.id);
    tree.set(clusterId, {
      clusterId,
      scopeId: scope.id,
      title: scope.name,
      directNodes: [],
      descendantNodes: [],
      childClusterIds: [],
      parentClusterId,
    });
    if (parentClusterId) {
      const parent = tree.get(parentClusterId);
      if (parent && !parent.childClusterIds.includes(clusterId)) {
        parent.childClusterIds.push(clusterId);
      }
    }
    return clusterId;
  };

  for (const node of nodes) {
    const scope = node.scope_id ? scopeById.get(node.scope_id) : undefined;
    let clusterId: string;
    if (scope) {
      clusterId = ensureScopeCluster(scope);
    } else {
      clusterId = `kind:${node.kind}`;
      if (!tree.has(clusterId)) {
        tree.set(clusterId, {
          clusterId,
          title: KIND_LABELS[node.kind],
          directNodes: [],
          descendantNodes: [],
          childClusterIds: [],
        });
      }
    }
    tree.get(clusterId)!.directNodes.push(node);
  }

  // 自底向上累计 descendantNodes（含自身直接节点）。
  const memo = new Map<string, ExecutionGraphNode[]>();
  const collect = (clusterId: string, guard: Set<string>): ExecutionGraphNode[] => {
    if (memo.has(clusterId)) return memo.get(clusterId)!;
    if (guard.has(clusterId)) return [];
    guard.add(clusterId);
    const entry = tree.get(clusterId);
    if (!entry) return [];
    const acc = [...entry.directNodes];
    for (const childId of entry.childClusterIds) {
      acc.push(...collect(childId, guard));
    }
    entry.descendantNodes = acc;
    memo.set(clusterId, acc);
    return acc;
  };
  for (const clusterId of tree.keys()) collect(clusterId, new Set());

  return tree;
}

export function ExecutionDagView({
  graph,
  scopes,
  loading,
  selectedNodeId,
  currentScopeId,
  onSelectNode,
}: ExecutionDagViewProps) {
  const [filter, setFilter] = useState<DagFilter>("all");
  const [expandedClusters, setExpandedClusters] = useState<Set<string>>(new Set());
  const [nodes, setNodes, onNodesChange] = useNodesState<Node>([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([]);

  const scopeById = useMemo(
    () => new Map((scopes ?? []).map((scope) => [scope.id, scope])),
    [scopes],
  );

  const filtered = useMemo(
    () => (graph ? filterNodes(graph, filter, currentScopeId) : { nodes: [], edges: [] }),
    [graph, filter, currentScopeId],
  );

  const clusterTree = useMemo(
    () => buildClusterTree(filtered.nodes, scopeById),
    [filtered.nodes, scopeById],
  );

  // 顶层聚类（无父聚类的），作为折叠态的根。
  const rootClusterIds = useMemo(
    () =>
      [...clusterTree.values()]
        .filter((entry) => !entry.parentClusterId)
        .sort((a, b) => b.descendantNodes.length - a.descendantNodes.length)
        .map((entry) => entry.clusterId),
    [clusterTree],
  );

  useEffect(() => {
    const flowNodes: Node[] = [];
    const flowEdges: Edge[] = [];
    // 记录每个原始执行节点最终落到哪个“可见容器”（叶子=自身；否则最近的折叠祖先聚类）。
    const nodeVisibleContainer = new Map<string, string>();

    // 递归渲染一个聚类：
    // - 折叠：渲染一个聚类容器节点，其后代所有执行节点映射到该容器。
    // - 展开：渲染聚类容器节点（可点击折叠）+ 递归渲染子聚类 + 直接任务叶子节点，
    //   并用父->子/父->任务的“归属边”连接，形成分层 DAG。
    const renderCluster = (clusterId: string) => {
      const entry = clusterTree.get(clusterId);
      if (!entry) return;
      const expanded = expandedClusters.has(clusterId);
      const childClusterCount = entry.childClusterIds.length;
      flowNodes.push(
        buildClusterNode(
          clusterId,
          entry.title,
          entry.descendantNodes,
          expanded,
          childClusterCount,
        ),
      );
      if (!expanded) {
        entry.descendantNodes.forEach((node) =>
          nodeVisibleContainer.set(node.id, clusterId),
        );
        return;
      }
      // 展开：直接任务叶子
      entry.directNodes.forEach((node) => {
        flowNodes.push(buildLeafNode(node, node.id === selectedNodeId));
        nodeVisibleContainer.set(node.id, node.id);
        flowEdges.push({
          id: `${clusterId}~>${node.id}`,
          source: clusterId,
          target: node.id,
          type: "smoothstep",
          style: { stroke: "#cbd5e1", strokeWidth: 1 },
        });
      });
      // 子聚类
      entry.childClusterIds.forEach((childId) => {
        flowEdges.push({
          id: `${clusterId}~>${childId}`,
          source: clusterId,
          target: childId,
          type: "smoothstep",
          style: { stroke: "#cbd5e1", strokeWidth: 1, strokeDasharray: "3 3" },
        });
        renderCluster(childId);
      });
    };

    rootClusterIds.forEach((clusterId) => renderCluster(clusterId));

    // 执行图原始依赖边：改写端点到其可见容器，去自环、去重。
    const seen = new Set<string>();
    filtered.edges.forEach((edge) => {
      const source = nodeVisibleContainer.get(edge.source);
      const target = nodeVisibleContainer.get(edge.target);
      if (!source || !target || source === target) return;
      const dedupe = `${source}->${target}:${edge.kind}`;
      if (seen.has(dedupe)) return;
      seen.add(dedupe);
      flowEdges.push(buildFlowEdge({ source, target, kind: edge.kind }));
    });

    const laidOut = layoutGraph(flowNodes, flowEdges, "TB");
    setNodes(laidOut);
    setEdges(flowEdges);
  }, [
    clusterTree,
    rootClusterIds,
    filtered.edges,
    expandedClusters,
    selectedNodeId,
    setNodes,
    setEdges,
  ]);

  const handleNodeClick: NodeMouseHandler<Node> = (_, node) => {
    const data = node.data as { kind?: string; clusterId?: string };
    if (data.kind === "cluster" && data.clusterId) {
      const clusterId = data.clusterId;
      setExpandedClusters((current) => {
        const next = new Set(current);
        if (next.has(clusterId)) {
          // 折叠时，连同其所有后代聚类一并折叠，避免残留展开态。
          next.delete(clusterId);
          const entry = clusterTree.get(clusterId);
          const stack = [...(entry?.childClusterIds ?? [])];
          while (stack.length) {
            const id = stack.pop()!;
            next.delete(id);
            const child = clusterTree.get(id);
            if (child) stack.push(...child.childClusterIds);
          }
        } else {
          next.add(clusterId);
        }
        return next;
      });
      return;
    }
    const raw = graph?.nodes.find((item) => item.id === node.id);
    if (raw) onSelectNode?.(raw);
  };

  const containerStyle: React.CSSProperties = {
    display: "flex",
    flexDirection: "column",
    height: "100%",
    minHeight: 0,
  };

  if (loading && !graph) {
    return (
      <div style={{ ...containerStyle, alignItems: "center", justifyContent: "center" }}>
        <Spin tip="加载执行图…" />
      </div>
    );
  }

  const isEmpty = !graph || graph.nodes.length === 0;

  return (
    <div style={containerStyle}>
      <div
        style={{
          padding: "8px 12px",
          borderBottom: "1px solid rgba(148,163,184,0.24)",
          display: "flex",
          gap: 12,
          alignItems: "center",
          flexWrap: "wrap",
        }}
      >
        <Segmented
          size="small"
          options={FILTER_OPTIONS}
          value={filter}
          onChange={(value) => setFilter(value as DagFilter)}
        />
        {expandedClusters.size > 0 ? (
          <a
            style={{ fontSize: 12 }}
            onClick={(event) => {
              event.preventDefault();
              setExpandedClusters(new Set());
            }}
          >
            全部折叠
          </a>
        ) : null}
      </div>
      <div style={{ flex: 1, minHeight: 0, position: "relative" }}>
        {isEmpty ? (
          <div style={{ height: "100%", display: "flex", alignItems: "center", justifyContent: "center" }}>
            <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无执行任务" />
          </div>
        ) : nodes.length === 0 ? (
          <div style={{ height: "100%", display: "flex", alignItems: "center", justifyContent: "center" }}>
            <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="当前筛选下暂无节点" />
          </div>
        ) : (
          <ReactFlow
            nodes={nodes}
            edges={edges}
            onNodesChange={onNodesChange}
            onEdgesChange={onEdgesChange}
            onNodeClick={handleNodeClick}
            nodesDraggable={false}
            nodesConnectable={false}
            elementsSelectable
            fitView
            minZoom={0.2}
            maxZoom={2.5}
          >
            <Background color="#d5d9e2" gap={20} />
            <Controls position="bottom-right" showInteractive={false} />
            <MiniMap position="bottom-left" pannable zoomable />
            <Panel position="top-right">
              <Tag>
                {rootClusterIds.length} 个顶层分组 · {filtered.nodes.length} 个任务
              </Tag>
            </Panel>
          </ReactFlow>
        )}
      </div>
    </div>
  );
}
