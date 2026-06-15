import {
  ApiOutlined,
  AppstoreOutlined,
  CloudServerOutlined,
  CodeOutlined,
  DatabaseOutlined,
  FunctionOutlined,
  GlobalOutlined,
  HddOutlined,
  ProjectOutlined,
  TagsOutlined,
} from "@ant-design/icons";
import { Handle, Position, type Node, type NodeProps } from "@xyflow/react";
import type { ReactNode } from "react";

import {
  architectureLayerLabels,
  nodeKindLabels,
} from "../localization";
import type { DesignNode, NodeKind } from "../types";
import { getArchitectureLayer } from "../utils/layout";

export type SemanticNodeData = {
  designNode: DesignNode;
  expanded?: boolean;
};

export type SemanticFlowNode = Node<SemanticNodeData, "semantic">;

const icons: Record<NodeKind, ReactNode> = {
  system: <ProjectOutlined />,
  service: <CloudServerOutlined />,
  component: <AppstoreOutlined />,
  interface: <ApiOutlined />,
  data: <DatabaseOutlined />,
  storage: <HddOutlined />,
  external: <GlobalOutlined />,
  function: <FunctionOutlined />,
  type: <TagsOutlined />,
};

export function SemanticNode({ data, selected }: NodeProps<SemanticFlowNode>) {
  const node = data.designNode;
  const architectureLayer = getArchitectureLayer(node);
  return (
    <div
      className={[
        "semantic-node",
        `semantic-node--${node.kind}`,
        selected ? "is-selected" : "",
        data.expanded ? "is-expanded" : "",
      ].join(" ")}
    >
      <Handle type="target" position={Position.Left} />
      <div className="semantic-node__header">
        <span className="semantic-node__icon">{icons[node.kind] ?? <CodeOutlined />}</span>
        <span>{nodeKindLabels[node.kind]}</span>
        <span className="semantic-node__layer">
          {architectureLayerLabels[architectureLayer]}
        </span>
        {node.has_children && <span className="semantic-node__depth">可细化</span>}
      </div>
      <strong className="semantic-node__title">{node.label}</strong>
      {!data.expanded && (
        <p className="semantic-node__description">
          {node.description || "暂无说明"}
        </p>
      )}
      {data.expanded && <div className="semantic-node__expanded-label">内部设计</div>}
      <Handle type="source" position={Position.Right} />
    </div>
  );
}
