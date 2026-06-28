import dagre from "dagre";
import type { Edge, Node } from "@xyflow/react";

import type { ArchitectureLayer, ArchitectureRole } from "../localization";
import type { DesignNode } from "../types";

const NODE_WIDTH = 230;
const NODE_HEIGHT = 120;
const LAYER_WIDTH = 820;
const LAYER_TOP_PADDING = 122;
const LAYER_ROW_HEIGHT = 128;
const LAYER_COLUMN_GAP = 258;
const LAYER_VERTICAL_GAP = 60;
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
    variable: "data",
  }[node.kind] as ArchitectureLayer;
}

export function getArchitectureRole(node: DesignNode): ArchitectureRole {
  const raw = String(node.details.architecture_role ?? "").toLowerCase();
  if (raw === "layer" || raw === "module") return raw;
  return "module";
}

export function isArchitectureLayerNode(node: DesignNode): boolean {
  return getArchitectureRole(node) === "layer";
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

export function layoutArchitecture<T extends Node>(nodes: T[]): T[] {
  const semanticNodes = nodes.filter((node) => {
    const data = node.data as { designNode?: DesignNode };
    return !node.parentId && Boolean(data.designNode);
  });
  const layers = semanticNodes.filter((node) =>
    isArchitectureLayerNode((node.data as { designNode: DesignNode }).designNode),
  );
  const fallbackLayer = layers[0];
  const layerByArchitecture = new Map<ArchitectureLayer, string>();
  layers.forEach((layer) => {
    const designNode = (layer.data as { designNode: DesignNode }).designNode;
    layerByArchitecture.set(getArchitectureLayer(designNode), layer.id);
  });
  const modulesByLayer = new Map<string, T[]>();
  nodes.forEach((node) => {
    const designNode = (node.data as { designNode: DesignNode }).designNode;
    if (!designNode || isArchitectureLayerNode(designNode)) return;
    const layerKey =
      designNode.parent_node_id ??
      layerByArchitecture.get(getArchitectureLayer(designNode)) ??
      fallbackLayer?.id;
    if (!layerKey) return;
    modulesByLayer.set(layerKey, [...(modulesByLayer.get(layerKey) ?? []), node]);
  });

  const positions = new Map<string, { x: number; y: number }>();
  let currentY = 80;
  layers.forEach((layer) => {
    positions.set(layer.id, { x: 80, y: currentY });
    const modules = modulesByLayer.get(layer.id) ?? [];
    modules.forEach((module, index) => {
      positions.set(module.id, {
        x: 48 + (index % 3) * LAYER_COLUMN_GAP,
        y: LAYER_TOP_PADDING + Math.floor(index / 3) * LAYER_ROW_HEIGHT,
      });
    });
    const rows = Math.max(1, Math.ceil(modules.length / 3));
    currentY += LAYER_TOP_PADDING + rows * LAYER_ROW_HEIGHT + LAYER_VERTICAL_GAP;
  });
  return nodes.map((node) => ({
    ...node,
    position: positions.get(node.id) ?? node.position,
  }));
}

export function architectureLayerHeight(moduleCount: number): number {
  const rows = Math.max(1, Math.ceil(moduleCount / 3));
  return LAYER_TOP_PADDING + rows * LAYER_ROW_HEIGHT + 32;
}

export function architectureLayerWidth(): number {
  return LAYER_WIDTH;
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
