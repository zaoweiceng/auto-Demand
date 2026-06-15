import type { Node } from "@xyflow/react";
import { describe, expect, it } from "vitest";

import type { DesignNode } from "../types";
import { hasCrowdedNodes, layoutArchitecture } from "./layout";

function node(
  id: string,
  layer: string,
  x = 0,
  y = 0,
): Node<{ designNode: DesignNode }> {
  return {
    id,
    position: { x, y },
    data: {
      designNode: {
        id,
        scope_id: "scope",
        node_key: id,
        kind: layer === "data" ? "storage" : "component",
        label: id,
        description: "",
        details: { architecture_layer: layer },
        position: { x, y },
        has_children: true,
      },
    },
  };
}

describe("architecture layout", () => {
  it("detects nodes without enough visual spacing", () => {
    expect(hasCrowdedNodes([node("web", "client"), node("api", "gateway", 50, 20)]))
      .toBe(true);
  });

  it("places architecture layers in separate columns", () => {
    const result = layoutArchitecture(
      [
        node("web", "client"),
        node("api", "gateway"),
        node("server", "backend"),
        node("db", "data"),
      ],
      [],
    );
    expect(result.map((item) => item.position.x)).toEqual([80, 470, 860, 1250]);
  });
});
