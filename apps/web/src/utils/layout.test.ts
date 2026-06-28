import type { Node } from "@xyflow/react";
import { describe, expect, it } from "vitest";

import type { DesignNode } from "../types";
import {
  architectureLayerHeight,
  hasCrowdedNodes,
  layoutArchitecture,
} from "./layout";

function node(
  id: string,
  role: "layer" | "module",
  parent?: string,
  x = 0,
  y = 0,
  details: Record<string, unknown> = {},
): Node<{ designNode: DesignNode }> {
  return {
    id,
    position: { x, y },
    data: {
      designNode: {
        id,
        scope_id: "scope",
        node_key: id,
        kind: role === "layer" ? "system" : "component",
        label: id,
        description: "",
        details: { architecture_role: role, ...details },
        position: { x, y },
        parent_node_id: parent,
        has_children: true,
      },
    },
    parentId: parent,
  };
}

describe("architecture layout", () => {
  it("detects nodes without enough visual spacing", () => {
    expect(hasCrowdedNodes([node("access", "layer"), node("service", "layer", undefined, 50, 20)]))
      .toBe(true);
  });

  it("places modules inside vertical architecture layers", () => {
    const result = layoutArchitecture([
      node("access", "layer"),
      node("service", "layer"),
      node("web", "module", "access"),
      node("cli", "module", "access"),
      node("api", "module", "service"),
    ]);
    expect(result.find((item) => item.id === "access")?.position).toEqual({ x: 80, y: 80 });
    expect(result.find((item) => item.id === "web")?.position).toEqual({ x: 48, y: 122 });
    expect(result.find((item) => item.id === "cli")?.position).toEqual({ x: 306, y: 122 });
    expect(result.find((item) => item.id === "service")?.position.y)
      .toBeGreaterThanOrEqual(80 + architectureLayerHeight(2));
  });

  it("uses architecture_layer when module parent is missing", () => {
    const result = layoutArchitecture([
      node("access", "layer", undefined, 0, 0, { architecture_layer: "client" }),
      node("data", "layer", undefined, 0, 0, { architecture_layer: "data" }),
      node("sqlite", "module", undefined, 0, 0, { architecture_layer: "data" }),
    ]);

    expect(result.find((item) => item.id === "sqlite")?.position).toEqual({
      x: 48,
      y: 122,
    });
    expect(result.find((item) => item.id === "data")?.position.y)
      .toBeGreaterThanOrEqual(80 + architectureLayerHeight(0));
  });
});
