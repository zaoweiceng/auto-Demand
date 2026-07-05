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
import { designStatusLabels } from "../localization";
import { recordOperation } from "../operationLog";
import { useWorkspaceStore } from "../store";
import type { DesignNode, DesignScope, ScopeGraph } from "../types";
import {
  architectureLayerHeight,
  architectureLayerWidth,
  getArchitectureRole,
  hasCrowdedNodes,
  isArchitectureLayerNode,
  layoutArchitecture,
  layoutGraph,
} from "../utils/layout";
import {
  SemanticNode,
  type SemanticFlowNode,
} from "./SemanticNode";

const nodeTypes = { semantic: SemanticNode };

function flowNodes(graph: ScopeGraph): SemanticFlowNode[] {
  if (graph.scope.depth !== 0) {
    return graph.nodes.map((node) => ({
      id: node.node_key,
      type: "semantic",
      position: node.position,
      data: { designNode: node },
    }));
  }

  const nodeKeys = new Set(graph.nodes.map((node) => node.node_key));
  const moduleCounts = new Map<string, number>();
  graph.nodes.forEach((node) => {
    if (node.parent_node_id) {
      moduleCounts.set(node.parent_node_id, (moduleCounts.get(node.parent_node_id) ?? 0) + 1);
    }
  });
  return [...graph.nodes]
    .sort((left, right) => {
      const leftRole = getArchitectureRole(left);
      const rightRole = getArchitectureRole(right);
      if (leftRole === rightRole) return 0;
      return leftRole === "layer" ? -1 : 1;
    })
    .map((node) => {
      const isModule = getArchitectureRole(node) === "module";
      const parentId = isModule && node.parent_node_id && nodeKeys.has(node.parent_node_id)
        ? node.parent_node_id
        : undefined;
      const isLayer = !parentId && isArchitectureLayerNode(node);
      return {
        id: node.node_key,
        type: "semantic",
        parentId,
        extent: parentId ? "parent" as const : undefined,
        position: node.position,
        data: { designNode: node, compact: true },
        style: isLayer
          ? {
              width: architectureLayerWidth(),
              height: architectureLayerHeight(moduleCounts.get(node.node_key) ?? 0),
            }
          : undefined,
      };
    });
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
  readOnly?: boolean;
}

export function DesignCanvas({ scopeId, scopes, readOnly = false }: Props) {
  const { message, modal } = App.useApp();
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
  const pendingChildKeys = useRef<Set<string>>(new Set());

  const graphQuery = useQuery({
    queryKey: ["graph", scopeId],
    queryFn: () => api.graph(scopeId!),
    enabled: Boolean(scopeId),
  });
  const childScopes = useMemo(
    () => {
      const candidates = scopes.filter((scope) => {
        const directSourceExpanded =
          scope.parent_scope_id === scopeId &&
          scope.source_node_id &&
          expanded.has(scope.source_node_id);
        if (directSourceExpanded) return true;
        if (scope.display_parent_scope_id !== scopeId) return false;
        const displaySource = graphQuery.data?.nodes.find(
          (node) => node.label === scope.name,
        );
        return displaySource ? expanded.has(displaySource.id) : false;
      });
      const byDisplaySlot = new Map<string, DesignScope>();
      candidates.forEach((scope) => {
        const displayParentId = scope.display_parent_scope_id ?? scope.parent_scope_id;
        const key = `${displayParentId ?? ""}:${scope.name}`;
        const previous = byDisplaySlot.get(key);
        const isReparented = scope.display_parent_scope_id && scope.parent_scope_id !== scopeId;
        const previousIsReparented =
          previous?.display_parent_scope_id && previous.parent_scope_id !== scopeId;
        if (!previous || (isReparented && !previousIsReparented)) {
          byDisplaySlot.set(key, scope);
        }
      });
      return [...byDisplaySlot.values()];
    },
    [expanded, graphQuery.data?.nodes, scopeId, scopes],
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
  const isRootScope = graphQuery.data?.scope.depth === 0;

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
    const baseEdges = graphQuery.data.scope.depth === 0
      ? []
      : flowEdges(graphQuery.data);
    const revisionKey = `${graphQuery.data.scope.id}:${graphQuery.data.scope.revision}`;
    if (
      graphQuery.data.scope.depth === 0 &&
      autoLayoutRevision.current !== revisionKey &&
      hasCrowdedNodes(baseNodes)
    ) {
      baseNodes = layoutArchitecture(baseNodes);
      autoLayoutRevision.current = revisionKey;
    }
    const nestedNodes: SemanticFlowNode[] = [];
    const nestedEdges: Edge[] = [];
    childQueriesRef.current.forEach((query, queryIndex) => {
      if (!query.data) return;
      const childScope = childScopes[queryIndex];
      const parent =
        graphQuery.data.nodes.find((node) => node.id === childScope.source_node_id) ??
        graphQuery.data.nodes.find(
          (node) =>
            childScope.display_parent_scope_id === graphQuery.data?.scope.id &&
            node.label === childScope.name,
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
          ? {
              ...node,
              parentId: isRootScope && !isArchitectureLayerNode(selectedNode)
                ? selectedNode.parent_node_id
                : undefined,
              extent: isRootScope && !isArchitectureLayerNode(selectedNode)
                ? "parent"
                : undefined,
              data: { ...node.data, designNode: selectedNode },
              style: isRootScope && isArchitectureLayerNode(selectedNode)
                ? {
                    ...(node.style ?? {}),
                    width: architectureLayerWidth(),
                  }
                : node.style,
            }
          : node,
      ),
    );
  }, [isRootScope, selectedNode, setNodes]);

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
        if (readOnly) return;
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
        recordOperation({
          message: `已粘贴节点副本：${clone.label}`,
          result: { scope_id: scopeId, node_key: clone.node_key },
        });
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [readOnly, remember, scopeId, selectedNode, setNode, setNodes]);

  const applyChangeSetMutation = useMutation({
    mutationFn: (changeSetId: string) => api.applyChangeSet(changeSetId),
    onSuccess: () => {
      message.success("设计变更集已应用，待重新确认");
      void queryClient.invalidateQueries({ queryKey: ["graph", scopeId] });
      void queryClient.invalidateQueries({ queryKey: ["scopes"] });
      void queryClient.invalidateQueries({ queryKey: ["changeSets"] });
      void queryClient.invalidateQueries({ queryKey: ["projects"] });
    },
    onError: (error) => message.error(error.message),
  });
  const saveMutation = useMutation({
    mutationFn: () => {
      const baseNodes = nodes.filter((node) => !node.id.includes("::"));
      const baseIds = new Set(baseNodes.map((node) => node.id));
      return api.previewChangeSet(graphQuery.data!.scope.project_id, {
        scope_id: scopeId!,
        nodes: baseNodes.map((node) => ({
          key: node.id,
          kind: node.data.designNode.kind,
          label: node.data.designNode.label,
          description: node.data.designNode.description,
          details: node.data.designNode.details,
          position: node.position,
          parent_node_id: isRootScope
            ? node.parentId ?? node.data.designNode.parent_node_id
            : node.data.designNode.parent_node_id,
          has_children: node.data.designNode.has_children,
        })),
        edges: isRootScope
          ? []
          : edges
              .filter((edge) => baseIds.has(edge.source) && baseIds.has(edge.target))
              .map((edge) => ({
                source: edge.source,
                target: edge.target,
                label: String(edge.label ?? ""),
                kind: "dependency",
              })),
        viewport,
        instruction: "画布编辑",
        source: "canvas",
      });
    },
    onSuccess: (changeSet) => {
      recordOperation({
        message: "画布变更预览已生成",
        result: { scope_id: scopeId, change_set_id: changeSet.id },
      });
      modal.confirm({
        title: "应用设计变更集？",
        content: `将检查 ${changeSet.impact_analysis.affected?.length ?? 1} 个设计层级。确认后系统会从父到子执行必要的最小递归调整，原版本可从版本树恢复。`,
        okText: "应用变更",
        onOk: () => applyChangeSetMutation.mutateAsync(changeSet.id),
      });
    },
    onError: (error) => {
      message.error(error.message);
      recordOperation({
        status: "failed",
        message: "画布设计保存失败",
        error: error.message,
        result: { scope_id: scopeId },
      });
    },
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
    onMutate: (variables) => {
      const key = childRequestKey(variables.parentScopeId, variables.node);
      pendingChildKeys.current.add(key);
    },
    onSuccess: (scope, variables) => {
      void queryClient.invalidateQueries({ queryKey: ["scopes"] });
      if (variables.mode === "open") setScope(scope.id);
      else if (!useWorkspaceStore.getState().expandedNodeKeys.has(variables.node.id)) {
        toggleExpanded(variables.node.id);
      }
      recordOperation({
        message: `已生成子级设计：${variables.node.label}`,
        result: { scope_id: scope.id, source_node_key: variables.node.node_key },
      });
    },
    onError: (error) => {
      message.error(error.message);
      recordOperation({
        status: "failed",
        message: "生成子级设计失败",
        error: error.message,
      });
    },
    onSettled: (_scope, _error, variables) => {
      const key = childRequestKey(variables.parentScopeId, variables.node);
      pendingChildKeys.current.delete(key);
    },
  });

  const childRequestKey = (parentScopeId: string, node: DesignNode) =>
    `${parentScopeId}:${node.id}`;

  const startChildGeneration = (
    node: DesignNode,
    mode: "open" | "expand",
  ) => {
    if (readOnly) {
      message.info("仓库解析完成前只能浏览已生成结构");
      return;
    }
    const parentScopeId = node.scope_id;
    const key = childRequestKey(parentScopeId, node);
    if (pendingChildKeys.current.has(key)) {
      message.info("该子级设计正在生成中");
      return;
    }
    pendingChildKeys.current.add(key);
    childMutation.mutate({ node, parentScopeId, mode });
  };

  const findChild = (node: DesignNode) =>
    scopes.find(
      (scope) =>
        scope.display_parent_scope_id === node.scope_id &&
        scope.parent_scope_id !== node.scope_id &&
        scope.name === node.label,
    ) ??
    scopes.find(
      (scope) =>
        scope.parent_scope_id === node.scope_id && scope.source_node_id === node.id,
    ) ??
    scopes.find(
      (scope) => scope.display_parent_scope_id === node.scope_id && scope.name === node.label,
    );

  const openChild: NodeMouseHandler<SemanticFlowNode> = (_, node) => {
    const child = findChild(node.data.designNode);
    if (child) {
      setScope(child.id);
      recordOperation({
        message: `已进入子级设计：${node.data.designNode.label}`,
        result: { scope_id: child.id, source_node_key: node.data.designNode.node_key },
      });
    }
    else startChildGeneration(node.data.designNode, "open");
  };

  const expandSelected = () => {
    if (!selectedNode) return;
    const child = findChild(selectedNode);
    if (child) {
      toggleExpanded(selectedNode.id);
      recordOperation({
        message: `已切换原地展开：${selectedNode.label}`,
        result: { scope_id: child.id, node_key: selectedNode.node_key },
      });
    }
    else startChildGeneration(selectedNode, "expand");
  };

  const onConnect = (connection: Connection) => {
    if (readOnly) return;
    if (isRootScope) {
      message.info("顶层架构图只表达分层和模块归属，不需要连线");
      recordOperation({ message: "已拦截顶层架构连线操作" });
      return;
    }
    remember();
    setEdges((current) => addEdge({ ...connection, type: "smoothstep" }, current));
    recordOperation({
      message: "已新增节点关系线",
      result: { scope_id: scopeId, source: connection.source, target: connection.target },
    });
  };

  const addNode = () => {
    if (readOnly) return;
    remember();
    const selectedIsLayer = selectedNode && isArchitectureLayerNode(selectedNode);
    const createModule = Boolean(isRootScope && selectedIsLayer);
    const key = `${createModule ? "module" : isRootScope ? "layer" : "component"}-${Date.now()}`;
    const moduleCount = createModule
      ? nodes.filter((node) => node.data.designNode.parent_node_id === selectedNode?.node_key).length
      : 0;
    const designNode: DesignNode = {
      id: key,
      scope_id: scopeId!,
      node_key: key,
      kind: isRootScope && !createModule ? "system" : "component",
      label: createModule ? "新模块" : isRootScope ? "新架构层" : "新组件",
      description: "请在右侧属性面板补充说明",
      details: {
        architecture_role: createModule ? "module" : isRootScope ? "layer" : "module",
      },
      position: createModule
        ? {
            x: 48 + (moduleCount % 3) * 258,
            y: 122 + Math.floor(moduleCount / 3) * 128,
          }
        : { x: 120, y: 120 + nodes.filter((node) => !node.parentId).length * 180 },
      parent_node_id: createModule ? selectedNode?.node_key : undefined,
      has_children: true,
    };
    setNodes((current) => [
      ...current.map((node) =>
        createModule && node.id === selectedNode?.node_key
          ? {
              ...node,
              style: {
                ...(node.style ?? {}),
                width: architectureLayerWidth(),
                height: architectureLayerHeight(moduleCount + 1),
              },
            }
          : node,
      ),
      {
        id: key,
        type: "semantic",
        parentId: createModule ? selectedNode?.node_key : undefined,
        extent: createModule ? "parent" : undefined,
        position: designNode.position,
        data: { designNode, compact: Boolean(isRootScope) },
        style: isRootScope && !createModule
          ? { width: architectureLayerWidth(), height: architectureLayerHeight(0) }
          : undefined,
      },
    ]);
    setNode(designNode);
    recordOperation({
      message: `已新增${createModule ? "模块" : isRootScope ? "架构层" : "组件"}：${designNode.label}`,
      result: { scope_id: scopeId, node_key: designNode.node_key },
    });
  };

  const deleteSelected = () => {
    if (readOnly) return;
    if (!selectedNode) return;
    remember();
    const removed = new Set([selectedNode.node_key]);
    if (isRootScope && isArchitectureLayerNode(selectedNode)) {
      nodes
        .filter((node) => node.data.designNode.parent_node_id === selectedNode.node_key)
        .forEach((node) => removed.add(node.id));
    }
    setNodes((current) => current.filter((node) => !removed.has(node.id)));
    setEdges((current) =>
      current.filter(
        (edge) =>
          !removed.has(edge.source) && !removed.has(edge.target),
      ),
    );
    setNode(undefined);
    recordOperation({
      message: `已删除节点：${selectedNode.label}`,
      result: { scope_id: scopeId, node_key: selectedNode.node_key },
    });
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
      onNodeClick={(_, node) => {
        const designNode = node.data.designNode;
        setNode(designNode);
        // 单击有子层级的模块时，主视图直接切换到该子层级；
        // 叶子节点（无子层级）仅选中，供编辑/删除。
        const child = findChild(designNode);
        if (child && child.id !== scopeId) {
          setScope(child.id);
          recordOperation({
            message: `已切换到设计层级：${designNode.label}`,
            result: { scope_id: child.id, source_node_key: designNode.node_key },
          });
        }
      }}
      onNodeDoubleClick={openChild}
      onNodeDragStart={remember}
      onMoveEnd={(_, nextViewport) => setViewport(nextViewport)}
      fitView
      deleteKeyCode={null}
      minZoom={0.2}
      maxZoom={2.5}
      nodesDraggable={!readOnly}
      nodesConnectable={!readOnly}
    >
      <Background color="#d5d9e2" gap={20} />
      <Controls position="bottom-right" />
      <MiniMap position="bottom-left" pannable zoomable />
      <Panel position="top-left" className="canvas-toolbar">
        <Space size={4}>
          <Tooltip title={isRootScope ? "新增层 / 模块" : "新增组件"}>
            <Button icon={<PlusOutlined />} disabled={readOnly} onClick={addNode} />
          </Tooltip>
          <Tooltip title="删除选中"><Button icon={<DeleteOutlined />} disabled={readOnly || !selectedNode} onClick={deleteSelected} /></Tooltip>
          <Tooltip title="撤销">
            <Button
              icon={<UndoOutlined />}
              disabled={readOnly}
              onClick={() => {
                const previous = history.current.pop();
                if (previous) {
                  setNodes(previous.nodes);
                  setEdges(previous.edges);
                  recordOperation({
                    message: "已撤销上一步画布操作",
                    result: { scope_id: scopeId },
                  });
                }
              }}
            />
          </Tooltip>
          <Tooltip title="自动布局">
            <Button
              icon={<ApartmentOutlined />}
              disabled={readOnly}
              onClick={() => {
                remember();
                setNodes((current) =>
                  graphQuery.data?.scope.depth === 0
                    ? layoutArchitecture(current)
                    : layoutGraph(current, edges),
                );
                recordOperation({
                  message: "已执行画布自动布局",
                  result: { scope_id: scopeId },
                });
              }}
            />
          </Tooltip>
          <Tooltip title="原地展开">
            <Button icon={<DownSquareOutlined />} disabled={readOnly || !selectedNode} onClick={expandSelected} />
          </Tooltip>
          <Button
            type="primary"
            icon={<SaveOutlined />}
            loading={saveMutation.isPending}
            disabled={readOnly}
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
    </ReactFlow>
  );
}
