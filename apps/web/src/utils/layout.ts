import dagre from "dagre";
import type { Edge, Node } from "@xyflow/react";

import type { ArchitectureLayer } from "../localization";
import type { DesignNode } from "../types";

const NODE_WIDTH = 230;
const NODE_HEIGHT = 120;
const LAYER_ORDER: ArchitectureLayer[] = [
  "client",
  "gateway",
  "backend",
  "data",
  "external",
];

export function getArchitectureLayer(node: DesignNode): ArchitectureLayer {
  const raw = String(
    node.details.architecture_layer ?? node.details.layer ?? "",
  ).toLowerCase();
  const aliases: Record<string, ArchitectureLayer> = {
    frontend: "client",
    "front-end": "client",
    ui: "client",
    api: "gateway",
    server: "backend",
    service: "backend",
    database: "data",
    storage: "data",
    integration: "external",
  };
  if (LAYER_ORDER.includes(raw as ArchitectureLayer)) {
    return raw as ArchitectureLayer;
  }
  if (aliases[raw]) return aliases[raw];
  return {
    system: "client",
    interface: "gateway",
    service: "backend",
    component: "backend",
    data: "data",
    storage: "data",
    external: "external",
    function: "backend",
    type: "data",
  }[node.kind] as ArchitectureLayer;
}

export function hasCrowdedNodes<T extends Node>(nodes: T[]): boolean {
  const baseNodes = nodes.filter((node) => !node.parentId);
  return baseNodes.some((node, index) =>
    baseNodes.slice(index + 1).some((other) => {
      const horizontalGap = Math.abs(node.position.x - other.position.x);
      const verticalGap = Math.abs(node.position.y - other.position.y);
      return horizontalGap < NODE_WIDTH + 44 && verticalGap < NODE_HEIGHT + 44;
    }),
  );
}

export function layoutArchitecture<T extends Node>(
  nodes: T[],
  edges: Edge[],
): T[] {
  const semanticNodes = nodes.filter((node) => {
    const data = node.data as { designNode?: DesignNode };
    return !node.parentId && Boolean(data.designNode);
  });
  const layers = new Map<ArchitectureLayer, T[]>();
  semanticNodes.forEach((node) => {
    const designNode = (node.data as { designNode: DesignNode }).designNode;
    const layer = getArchitectureLayer(designNode);
    layers.set(layer, [...(layers.get(layer) ?? []), node]);
  });
  const visibleLayers = LAYER_ORDER.filter((layer) => layers.has(layer));
  if (visibleLayers.length <= 1) return layoutGraph(nodes, edges);

  const positions = new Map<string, { x: number; y: number }>();
  visibleLayers.forEach((layer, column) => {
    (layers.get(layer) ?? []).forEach((node, row) => {
      positions.set(node.id, {
        x: 80 + column * 390,
        y: 100 + row * 220,
      });
    });
  });
  return nodes.map((node) => ({
    ...node,
    position: positions.get(node.id) ?? node.position,
  }));
}

export function layoutGraph<T extends Node>(
  nodes: T[],
  edges: Edge[],
  direction: "LR" | "TB" = "LR",
): T[] {
  const graph = new dagre.graphlib.Graph();
  graph.setDefaultEdgeLabel(() => ({}));
  graph.setGraph({
    rankdir: direction,
    ranksep: 170,
    nodesep: 110,
    edgesep: 45,
    marginx: 60,
    marginy: 60,
  });
  nodes.forEach((node) => {
    const expanded = Boolean(
      (node.data as { expanded?: boolean } | undefined)?.expanded,
    );
    graph.setNode(node.id, {
      width: expanded ? 560 : NODE_WIDTH,
      height: expanded ? 380 : NODE_HEIGHT,
    });
  });
  edges.forEach((edge) => graph.setEdge(edge.source, edge.target));
  dagre.layout(graph);
  return nodes.map((node) => {
    const point = graph.node(node.id);
    const expanded = Boolean(
      (node.data as { expanded?: boolean } | undefined)?.expanded,
    );
    const width = expanded ? 560 : NODE_WIDTH;
    const height = expanded ? 380 : NODE_HEIGHT;
    return {
      ...node,
      position: { x: point.x - width / 2, y: point.y - height / 2 },
    };
  });
}
