import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  App,
  Button,
  Descriptions,
  Empty,
  List,
  Space,
  Spin,
  Tabs,
  Tag,
  Tooltip,
  Typography,
} from "antd";

import { api } from "../api";
import { useWorkspaceStore } from "../store";

interface ContextPanelProps {
  projectId?: string;
}

// 可折叠原始 JSON，仅在 advanced 模式使用。
function RawJson({ label, value }: { label: string; value: unknown }) {
  return (
    <details style={{ marginTop: 8 }}>
      <summary style={{ cursor: "pointer" }}>{label}</summary>
      <pre
        style={{
          maxHeight: 240,
          overflow: "auto",
          background: "#f5f5f5",
          padding: 8,
          borderRadius: 4,
          fontSize: 12,
        }}
      >
        {JSON.stringify(value, null, 2)}
      </pre>
    </details>
  );
}

export function ContextPanel({ projectId }: ContextPanelProps) {
  const uiDetailMode = useWorkspaceStore((state) => state.uiDetailMode);
  const enabled = Boolean(projectId);
  const queryClient = useQueryClient();
  const { message } = App.useApp();

  const projectsQuery = useQuery({
    queryKey: ["projects"],
    queryFn: () => api.projects(),
  });
  const technologyQuery = useQuery({
    queryKey: ["technology", projectId],
    queryFn: () => api.technology(projectId!),
    enabled,
  });
  const capabilitiesQuery = useQuery({
    queryKey: ["capabilities", projectId],
    queryFn: () => api.capabilities(projectId!),
    enabled,
  });
  const contractsQuery = useQuery({
    queryKey: ["interfaceContracts", projectId],
    queryFn: () => api.interfaceContracts(projectId!),
    enabled,
  });
  const repositoryQuery = useQuery({
    queryKey: ["repositoryAnalysis", projectId],
    queryFn: () => api.repositoryAnalysis(projectId!),
    enabled,
  });

  const pruneCapabilitiesMutation = useMutation({
    mutationFn: () => api.pruneCapabilities(projectId!),
    onSuccess: (rows) => {
      queryClient.setQueryData(["capabilities", projectId], rows);
      void queryClient.invalidateQueries({
        queryKey: ["capabilities", projectId],
      });
      message.success("已精简共享能力目录，仅保留跨组件契约与外部能力");
    },
    onError: (error) => message.error(`精简失败：${error.message}`),
  });

  const project = projectsQuery.data?.find((item) => item.id === projectId);

  if (!projectId) {
    return <Empty description="请选择项目以查看上下文" />;
  }

  // ── 项目摘要 ──
  const summaryTab = (
    <Space direction="vertical" style={{ width: "100%" }} size={12}>
      {project ? (
        <Descriptions column={1} size="small" title={project.name}>
          <Descriptions.Item label="目标">
            {project.goal || "—"}
          </Descriptions.Item>
          <Descriptions.Item label="描述">
            {project.description || "—"}
          </Descriptions.Item>
          {uiDetailMode !== "novice" && (
            <Descriptions.Item label="类型">
              {project.kind === "existing" ? "既有仓库" : "全新项目"}
            </Descriptions.Item>
          )}
        </Descriptions>
      ) : (
        <Empty description="暂无项目信息" />
      )}
      <Typography.Paragraph type="secondary" style={{ marginBottom: 0 }}>
        {technologyQuery.data?.content.summary || "系统摘要生成后会显示在这里。"}
      </Typography.Paragraph>
      {uiDetailMode === "advanced" && project && (
        <RawJson label="项目原始数据" value={project} />
      )}
    </Space>
  );

  // ── 技术路线 ──
  const technologyTab = technologyQuery.isLoading ? (
    <Spin />
  ) : technologyQuery.data ? (
    <Space direction="vertical" style={{ width: "100%" }} size={8}>
      <Typography.Paragraph>
        {technologyQuery.data.content.summary || "—"}
      </Typography.Paragraph>
      {uiDetailMode !== "novice" && (
        <List
          size="small"
          dataSource={technologyQuery.data.content.items}
          locale={{ emptyText: "暂无技术条目" }}
          renderItem={(item) => (
            <List.Item>
              <List.Item.Meta
                title={
                  <Space size={4}>
                    <span>{item.name}</span>
                    {item.choice && <Tag>{item.choice}</Tag>}
                  </Space>
                }
                description={item.purpose}
              />
            </List.Item>
          )}
        />
      )}
      {uiDetailMode === "advanced" && (
        <RawJson label="技术路线原始数据" value={technologyQuery.data} />
      )}
    </Space>
  ) : (
    <Empty description="暂无技术路线" />
  );

  // ── 共享能力 ──
  const capabilities = capabilitiesQuery.data ?? [];
  const pruneAction =
    uiDetailMode !== "novice" ? (
      <div style={{ display: "flex", justifyContent: "flex-end" }}>
        <Tooltip title="仅保留跨组件共用/协调的接口、类型契约与外部能力，移除仅属单个模块的内部实现，避免稀释模型上下文">
          <Button
            size="small"
            loading={pruneCapabilitiesMutation.isPending}
            onClick={() => pruneCapabilitiesMutation.mutate()}
          >
            精简目录
          </Button>
        </Tooltip>
      </div>
    ) : null;
  const capabilitiesTab = capabilitiesQuery.isLoading ? (
    <Spin />
  ) : capabilities.length === 0 ? (
    <Space direction="vertical" style={{ width: "100%" }} size={8}>
      {pruneAction}
      <Empty description="暂无共享能力" />
    </Space>
  ) : (
    <Space direction="vertical" style={{ width: "100%" }} size={8}>
      {pruneAction}
      <List
        size="small"
        dataSource={capabilities}
        renderItem={(item) => (
          <List.Item>
            {uiDetailMode === "novice" ? (
              <Typography.Text>{item.name}</Typography.Text>
            ) : (
              <List.Item.Meta
                title={
                  <Space size={4}>
                    <span>{item.name}</span>
                    <Tag>{item.category}</Tag>
                    {item.status === "needs_review" && (
                      <Tag color="gold">待补全</Tag>
                    )}
                  </Space>
                }
                description={item.summary || item.provider}
              />
            )}
          </List.Item>
        )}
      />
      {uiDetailMode === "advanced" && (
        <RawJson label="共享能力原始数据" value={capabilities} />
      )}
    </Space>
  );

  // ── 机器接口清单 ──
  const contracts = contractsQuery.data;
  const contractsTab = contractsQuery.isLoading ? (
    <Spin />
  ) : !contracts ? (
    <Empty description="暂无接口清单" />
  ) : (
    <Space direction="vertical" style={{ width: "100%" }} size={8}>
      <Space size={8}>
        <Tag>接口 {contracts.interfaces.length}</Tag>
        <Tag color="warning">待联调 {contracts.deferred_interfaces.length}</Tag>
      </Space>
      {uiDetailMode !== "novice" && (
        <List
          size="small"
          dataSource={contracts.deferred_interfaces}
          locale={{ emptyText: "没有待联调接口桩" }}
          renderItem={(item) => (
            <List.Item>
              <List.Item.Meta
                title={
                  <Space size={4}>
                    <span>{item.interface_id}</span>
                    <Tag>{item.status}</Tag>
                  </Space>
                }
                description={item.signature}
              />
            </List.Item>
          )}
        />
      )}
      {uiDetailMode === "advanced" && (
        <RawJson label="接口清单原始数据" value={contracts} />
      )}
    </Space>
  );

  // ── 仓库事实 ──
  const repository = repositoryQuery.data;
  const repositoryTab = repositoryQuery.isLoading ? (
    <Spin />
  ) : !repository ? (
    <Empty description="暂无仓库解析" />
  ) : (
    <Space direction="vertical" style={{ width: "100%" }} size={8}>
      <Descriptions column={1} size="small">
        <Descriptions.Item label="状态">{repository.status}</Descriptions.Item>
        <Descriptions.Item label="进度">
          {Math.round(repository.progress * 100)}%
        </Descriptions.Item>
        {uiDetailMode !== "novice" && (
          <>
            <Descriptions.Item label="文件数">
              {repository.processed_files}/{repository.total_files}
            </Descriptions.Item>
            <Descriptions.Item label="发现节点">
              {repository.discovered_nodes}
            </Descriptions.Item>
          </>
        )}
      </Descriptions>
      {uiDetailMode === "advanced" && (
        <RawJson label="仓库解析原始数据" value={repository} />
      )}
    </Space>
  );

  return (
    <Tabs
      size="small"
      items={[
        { key: "summary", label: "项目摘要", children: summaryTab },
        { key: "technology", label: "技术路线", children: technologyTab },
        { key: "capabilities", label: "共享能力", children: capabilitiesTab },
        { key: "contracts", label: "接口清单", children: contractsTab },
        { key: "repository", label: "仓库事实", children: repositoryTab },
      ]}
    />
  );
}
