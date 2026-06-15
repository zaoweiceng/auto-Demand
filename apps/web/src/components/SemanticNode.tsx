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

import type { DesignNode, NodeKind } from "../types";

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

const labels: Record<NodeKind, string> = {
  system: "系统",
  service: "服务",
  component: "组件",
  interface: "接口",
  data: "数据模型",
  storage: "存储",
  external: "外部依赖",
  function: "函数",
  type: "类型",
};

export function SemanticNode({ data, selected }: NodeProps<SemanticFlowNode>) {
  const node = data.designNode;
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
        <span>{labels[node.kind]}</span>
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
