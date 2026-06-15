import dagre from "dagre";
import type { Edge, Node } from "@xyflow/react";

export function layoutGraph<T extends Node>(
  nodes: T[],
  edges: Edge[],
  direction: "LR" | "TB" = "LR",
): T[] {
  const graph = new dagre.graphlib.Graph();
  graph.setDefaultEdgeLabel(() => ({}));
  graph.setGraph({ rankdir: direction, ranksep: 90, nodesep: 60 });
  nodes.forEach((node) => {
    const expanded = Boolean(
      (node.data as { expanded?: boolean } | undefined)?.expanded,
    );
    graph.setNode(node.id, {
      width: expanded ? 560 : 230,
      height: expanded ? 380 : 120,
    });
  });
  edges.forEach((edge) => graph.setEdge(edge.source, edge.target));
  dagre.layout(graph);
  return nodes.map((node) => {
    const point = graph.node(node.id);
    const expanded = Boolean(
      (node.data as { expanded?: boolean } | undefined)?.expanded,
    );
    const width = expanded ? 560 : 230;
    const height = expanded ? 380 : 120;
    return {
      ...node,
      position: { x: point.x - width / 2, y: point.y - height / 2 },
    };
  });
}
