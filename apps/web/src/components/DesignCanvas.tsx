import {
  ApartmentOutlined,
  DeleteOutlined,
  DownSquareOutlined,
  PlusOutlined,
  SaveOutlined,
  UndoOutlined,
} from "@ant-design/icons";
import {
  Background,
  Controls,
  MiniMap,
  Panel,
  ReactFlow,
  addEdge,
  useEdgesState,
  useNodesState,
  type Connection,
  type Edge,
  type NodeMouseHandler,
  type Viewport,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { useMutation, useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { App, Button, Empty, Space, Tag, Tooltip } from "antd";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { api } from "../api";
import {
  architectureLayerLabels,
  designStatusLabels,
} from "../localization";
import { useWorkspaceStore } from "../store";
import type { DesignNode, DesignScope, ScopeGraph } from "../types";
import {
  hasCrowdedNodes,
  layoutArchitecture,
  layoutGraph,
} from "../utils/layout";
import {
  SemanticNode,
  type SemanticFlowNode,
} from "./SemanticNode";

const nodeTypes = { semantic: SemanticNode };

function flowNodes(graph: ScopeGraph): SemanticFlowNode[] {
  return graph.nodes.map((node) => ({
    id: node.node_key,
    type: "semantic",
    position: node.position,
    data: { designNode: node },
  }));
}

function flowEdges(graph: ScopeGraph): Edge[] {
  return graph.edges.map((edge) => ({
    id: edge.id,
    source: edge.source_node_key,
    target: edge.target_node_key,
    label: edge.label,
    type: "smoothstep",
  }));
}

interface Props {
  scopeId?: string;
  scopes: DesignScope[];
}

export function DesignCanvas({ scopeId, scopes }: Props) {
  const { message } = App.useApp();
  const queryClient = useQueryClient();
  const setScope = useWorkspaceStore((state) => state.setScope);
  const selectedNode = useWorkspaceStore((state) => state.selectedNode);
  const setNode = useWorkspaceStore((state) => state.setNode);
  const expanded = useWorkspaceStore((state) => state.expandedNodeKeys);
  const toggleExpanded = useWorkspaceStore((state) => state.toggleExpanded);
  const [viewport, setViewport] = useState<Viewport>();
  const history = useRef<Array<{ nodes: SemanticFlowNode[]; edges: Edge[] }>>([]);
  const copiedNode = useRef<DesignNode | undefined>(undefined);
  const autoLayoutRevision = useRef<string | undefined>(undefined);

  const graphQuery = useQuery({
    queryKey: ["graph", scopeId],
    queryFn: () => api.graph(scopeId!),
    enabled: Boolean(scopeId),
  });
  const childScopes = useMemo(
    () =>
      scopes.filter(
        (scope) =>
          scope.parent_scope_id === scopeId &&
          scope.source_node_id &&
          expanded.has(scope.source_node_id),
      ),
    [expanded, scopeId, scopes],
  );
  const childQueries = useQueries({
    queries: childScopes.map((scope) => ({
      queryKey: ["graph", scope.id],
      queryFn: () => api.graph(scope.id),
    })),
  });
  const childQueriesRef = useRef(childQueries);
  childQueriesRef.current = childQueries;
  const childDataVersion = childQueries
    .map((query) => query.dataUpdatedAt)
    .join(":");
  const [nodes, setNodes, onNodesChange] = useNodesState<SemanticFlowNode>([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([]);

  useEffect(() => {
    if (!graphQuery.data) return;
    let baseNodes = flowNodes(graphQuery.data).map((node) => {
      const source = graphQuery.data.nodes.find((item) => item.node_key === node.id);
      const isExpanded = source ? expanded.has(source.id) : false;
      return isExpanded
        ? {
            ...node,
            style: { width: 560, height: 380 },
            data: { ...node.data, expanded: true },
          }
        : node;
    });
    const baseEdges = flowEdges(graphQuery.data);
    const revisionKey = `${graphQuery.data.scope.id}:${graphQuery.data.scope.revision}`;
    if (
      graphQuery.data.scope.depth === 0 &&
      autoLayoutRevision.current !== revisionKey &&
      hasCrowdedNodes(baseNodes)
    ) {
      baseNodes = layoutArchitecture(baseNodes, baseEdges);
      autoLayoutRevision.current = revisionKey;
    }
    const nestedNodes: SemanticFlowNode[] = [];
    const nestedEdges: Edge[] = [];
    childQueriesRef.current.forEach((query, queryIndex) => {
      if (!query.data) return;
      const childScope = childScopes[queryIndex];
      const parent = graphQuery.data.nodes.find(
        (node) => node.id === childScope.source_node_id,
      );
      if (!parent) return;
      query.data.nodes.forEach((node, index) => {
        nestedNodes.push({
          id: `${parent.node_key}::${node.node_key}`,
          type: "semantic",
          parentId: parent.node_key,
          extent: "parent",
          position: { x: 25 + (index % 2) * 255, y: 82 + Math.floor(index / 2) * 135 },
          data: { designNode: node },
          style: { width: 230 },
        });
      });
      query.data.edges.forEach((edge) => {
        nestedEdges.push({
          id: `${parent.node_key}::${edge.id}`,
          source: `${parent.node_key}::${edge.source_node_key}`,
          target: `${parent.node_key}::${edge.target_node_key}`,
          label: edge.label,
          type: "smoothstep",
        });
      });
    });
    setNodes([...baseNodes, ...nestedNodes]);
    setEdges([...baseEdges, ...nestedEdges]);
  }, [
    childDataVersion,
    childScopes,
    expanded,
    graphQuery.data,
    setEdges,
    setNodes,
  ]);

  useEffect(() => {
    if (!selectedNode) return;
    setNodes((current) =>
      current.map((node) =>
        node.data.designNode.id === selectedNode.id
          ? { ...node, data: { ...node.data, designNode: selectedNode } }
          : node,
      ),
    );
  }, [selectedNode, setNodes]);

  const remember = useCallback(() => {
    history.current.push({
      nodes: structuredClone(nodes),
      edges: structuredClone(edges),
    });
    history.current = history.current.slice(-30);
  }, [edges, nodes]);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (!(event.metaKey || event.ctrlKey)) return;
      const target = event.target as HTMLElement | null;
      if (target?.matches("input, textarea, [contenteditable='true']")) return;
      if (event.key.toLowerCase() === "c" && selectedNode?.scope_id === scopeId) {
        copiedNode.current = structuredClone(selectedNode);
      }
      if (event.key.toLowerCase() === "v" && copiedNode.current) {
        event.preventDefault();
        remember();
        const source = copiedNode.current;
        const key = `${source.node_key}-copy-${Date.now()}`;
        const clone: DesignNode = {
          ...structuredClone(source),
          id: key,
          node_key: key,
          label: `${source.label} 副本`,
          position: { x: source.position.x + 40, y: source.position.y + 40 },
          has_children: false,
        };
        setNodes((current) => [
          ...current,
          {
            id: key,
            type: "semantic",
            position: clone.position,
            data: { designNode: clone },
          },
        ]);
        setNode(clone);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [remember, scopeId, selectedNode, setNode, setNodes]);

  const saveMutation = useMutation({
    mutationFn: () => {
      const baseNodes = nodes.filter((node) => !node.parentId);
      const baseIds = new Set(baseNodes.map((node) => node.id));
      return api.saveGraph(scopeId!, {
        nodes: baseNodes.map((node) => ({
          key: node.id,
          kind: node.data.designNode.kind,
          label: node.data.designNode.label,
          description: node.data.designNode.description,
          details: node.data.designNode.details,
          position: node.position,
          parent_node_id: node.data.designNode.parent_node_id,
          has_children: node.data.designNode.has_children,
        })),
        edges: edges
          .filter((edge) => baseIds.has(edge.source) && baseIds.has(edge.target))
          .map((edge) => ({
            source: edge.source,
            target: edge.target,
            label: String(edge.label ?? ""),
            kind: "dependency",
          })),
        viewport,
        reason: "画布编辑",
      });
    },
    onSuccess: () => {
      message.success("设计已保存，待重新确认");
      void queryClient.invalidateQueries({ queryKey: ["graph", scopeId] });
      void queryClient.invalidateQueries({ queryKey: ["scopes"] });
    },
    onError: (error) => message.error(error.message),
  });

  const childMutation = useMutation({
    mutationFn: ({
      node,
      parentScopeId,
    }: {
      node: DesignNode;
      parentScopeId: string;
      mode: "open" | "expand";
    }) => api.generateChild(parentScopeId, node.node_key),
    onSuccess: (scope, variables) => {
      void queryClient.invalidateQueries({ queryKey: ["scopes"] });
      if (variables.mode === "open") setScope(scope.id);
      else if (!useWorkspaceStore.getState().expandedNodeKeys.has(variables.node.id)) {
        toggleExpanded(variables.node.id);
      }
    },
    onError: (error) => message.error(error.message),
  });

  const findChild = (node: DesignNode) =>
    scopes.find(
      (scope) =>
        scope.parent_scope_id === node.scope_id && scope.source_node_id === node.id,
    );

  const openChild: NodeMouseHandler<SemanticFlowNode> = (_, node) => {
    const child = findChild(node.data.designNode);
    if (child) setScope(child.id);
    else
      childMutation.mutate({
        node: node.data.designNode,
        parentScopeId: node.data.designNode.scope_id,
        mode: "open",
      });
  };

  const expandSelected = () => {
    if (!selectedNode) return;
    const child = findChild(selectedNode);
    if (child) toggleExpanded(selectedNode.id);
    else
      childMutation.mutate({
        node: selectedNode,
        parentScopeId: selectedNode.scope_id,
        mode: "expand",
      });
  };

  const onConnect = (connection: Connection) => {
    remember();
    setEdges((current) => addEdge({ ...connection, type: "smoothstep" }, current));
  };

  const addNode = () => {
    remember();
    const key = `component-${Date.now()}`;
    const designNode: DesignNode = {
      id: key,
      scope_id: scopeId!,
      node_key: key,
      kind: "component",
      label: "新组件",
      description: "请在右侧属性面板补充说明",
      details: {},
      position: { x: 120, y: 120 },
      has_children: false,
    };
    setNodes((current) => [
      ...current,
      { id: key, type: "semantic", position: designNode.position, data: { designNode } },
    ]);
    setNode(designNode);
  };

  const deleteSelected = () => {
    if (!selectedNode) return;
    remember();
    setNodes((current) => current.filter((node) => node.id !== selectedNode.node_key));
    setEdges((current) =>
      current.filter(
        (edge) =>
          edge.source !== selectedNode.node_key && edge.target !== selectedNode.node_key,
      ),
    );
    setNode(undefined);
  };

  if (!scopeId) {
    return <Empty className="canvas-empty" description="生成项目架构后开始设计" />;
  }

  return (
    <ReactFlow
      nodes={nodes}
      edges={edges}
      nodeTypes={nodeTypes}
      onNodesChange={onNodesChange}
      onEdgesChange={onEdgesChange}
      onConnect={onConnect}
      onNodeClick={(_, node) => setNode(node.data.designNode)}
      onNodeDoubleClick={openChild}
      onNodeDragStart={remember}
      onMoveEnd={(_, nextViewport) => setViewport(nextViewport)}
      fitView
      deleteKeyCode={null}
      minZoom={0.2}
      maxZoom={2.5}
    >
      <Background color="#d5d9e2" gap={20} />
      <Controls position="bottom-right" />
      <MiniMap position="bottom-left" pannable zoomable />
      <Panel position="top-left" className="canvas-toolbar">
        <Space size={4}>
          <Tooltip title="新增组件"><Button icon={<PlusOutlined />} onClick={addNode} /></Tooltip>
          <Tooltip title="删除选中"><Button icon={<DeleteOutlined />} disabled={!selectedNode} onClick={deleteSelected} /></Tooltip>
          <Tooltip title="撤销">
            <Button
              icon={<UndoOutlined />}
              onClick={() => {
                const previous = history.current.pop();
                if (previous) {
                  setNodes(previous.nodes);
                  setEdges(previous.edges);
                }
              }}
            />
          </Tooltip>
          <Tooltip title="自动布局">
            <Button
              icon={<ApartmentOutlined />}
              onClick={() => {
                remember();
                setNodes((current) =>
                  graphQuery.data?.scope.depth === 0
                    ? layoutArchitecture(current, edges)
                    : layoutGraph(current, edges),
                );
              }}
            />
          </Tooltip>
          <Tooltip title="原地展开">
            <Button icon={<DownSquareOutlined />} disabled={!selectedNode} onClick={expandSelected} />
          </Tooltip>
          <Button
            type="primary"
            icon={<SaveOutlined />}
            loading={saveMutation.isPending}
            onClick={() => saveMutation.mutate()}
          >
            保存
          </Button>
        </Space>
      </Panel>
      <Panel position="top-right">
        {graphQuery.data && (
          <Tag>{designStatusLabels[graphQuery.data.scope.status]}</Tag>
        )}
      </Panel>
      {graphQuery.data?.scope.depth === 0 && (
        <Panel position="bottom-center" className="architecture-legend">
          {Object.values(architectureLayerLabels).map((label, index) => (
            <span key={label}>
              {index > 0 && <b>→</b>}
              {label}
            </span>
          ))}
        </Panel>
      )}
    </ReactFlow>
  );
}
