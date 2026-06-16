import {
  CheckOutlined,
  CodeOutlined,
  ExperimentOutlined,
  HistoryOutlined,
  NodeIndexOutlined,
  RobotOutlined,
} from "@ant-design/icons";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Alert,
  App,
  Button,
  Descriptions,
  Divider,
  Input,
  List,
  Modal,
  Select,
  Space,
  Spin,
  Tag,
  Typography,
} from "antd";
import { useState } from "react";

import { api } from "../api";
import {
  architectureLayerLabels,
  architectureRoleLabels,
  designStatusLabels,
  localizeFileAction,
  localizeRevisionReason,
} from "../localization";
import { recordOperation } from "../operationLog";
import { useWorkspaceStore } from "../store";
import type {
  DesignScope,
  ImplementationRun,
  NodeKind,
  Project,
} from "../types";
import {
  getArchitectureLayer,
  getArchitectureRole,
  isArchitectureLayerNode,
} from "../utils/layout";

const nodeKinds: Array<{ value: NodeKind; label: string }> = [
  { value: "system", label: "系统" },
  { value: "service", label: "服务" },
  { value: "component", label: "组件" },
  { value: "interface", label: "接口" },
  { value: "data", label: "数据模型" },
  { value: "storage", label: "存储" },
  { value: "external", label: "外部依赖" },
  { value: "function", label: "函数" },
  { value: "type", label: "类型声明" },
];

interface Props {
  project?: Project;
  scope?: DesignScope;
  hasProvider: boolean;
  onSettings: () => void;
}

export function InspectorPanel({
  project,
  scope,
  hasProvider,
  onSettings,
}: Props) {
  const { message, modal } = App.useApp();
  const queryClient = useQueryClient();
  const selectedNode = useWorkspaceStore((state) => state.selectedNode);
  const updateNode = useWorkspaceStore((state) => state.updateSelectedNode);
  const preview = useWorkspaceStore((state) => state.redesignPreview);
  const setPreview = useWorkspaceStore((state) => state.setRedesignPreview);
  const setScope = useWorkspaceStore((state) => state.setScope);
  const [instruction, setInstruction] = useState("");
  const [implementation, setImplementation] = useState<ImplementationRun>();
  const [historyOpen, setHistoryOpen] = useState(false);

  const intakeQuery = useQuery({
    queryKey: ["intake", project?.id],
    queryFn: () => api.latestIntake(project!.id),
    enabled: Boolean(project),
  });
  const revisionsQuery = useQuery({
    queryKey: ["revisions", scope?.id],
    queryFn: () => api.revisions(scope!.id),
    enabled: Boolean(scope && historyOpen),
  });
  const graphQuery = useQuery({
    queryKey: ["graph", scope?.id],
    queryFn: () => api.graph(scope!.id),
    enabled: Boolean(scope && scope.depth === 0),
  });
  const intakeMutation = useMutation({
    mutationFn: () => api.intake(project!.id),
    onSuccess: (job) => {
      if (job.status === "failed") message.error(job.error || "需求细化失败");
      else message.success("项目简报与计划已生成");
      recordOperation({
        projectId: project?.id,
        status: job.status === "failed" ? "failed" : "completed",
        message: job.status === "failed" ? "需求细化失败" : "项目简报与计划已生成",
        error: job.error,
        result: { job_id: job.id },
      });
      void queryClient.invalidateQueries({ queryKey: ["intake", project?.id] });
    },
    onError: (error) => {
      message.error(error.message);
      recordOperation({
        projectId: project?.id,
        status: "failed",
        message: "需求细化请求失败",
        error: error.message,
      });
    },
  });
  const rootMutation = useMutation({
    mutationFn: () => api.generateRoot(project!.id),
    onSuccess: (created) => {
      setScope(created.id);
      void queryClient.invalidateQueries({ queryKey: ["scopes", project?.id] });
      message.success("顶层架构已生成");
      recordOperation({
        projectId: project?.id,
        message: "顶层架构已生成",
        result: { scope_id: created.id },
      });
    },
    onError: (error) => {
      message.error(error.message);
      recordOperation({
        projectId: project?.id,
        status: "failed",
        message: "生成顶层架构失败",
        error: error.message,
      });
    },
  });
  const approveMutation = useMutation({
    mutationFn: () => api.approveScope(scope!.id),
    onSuccess: () => {
      message.success("当前设计已确认");
      void queryClient.invalidateQueries({ queryKey: ["scopes", project?.id] });
      void queryClient.invalidateQueries({ queryKey: ["graph", scope?.id] });
      recordOperation({
        projectId: project?.id,
        message: "当前设计已确认",
        result: { scope_id: scope?.id },
      });
    },
    onError: (error) => {
      message.error(error.message);
      recordOperation({
        projectId: project?.id,
        status: "failed",
        message: "确认当前设计失败",
        error: error.message,
        result: { scope_id: scope?.id },
      });
    },
  });
  const redesignMutation = useMutation({
    mutationFn: (requestedInstruction?: string) =>
      api.redesign(scope!.id, requestedInstruction ?? instruction),
    onSuccess: (previewResult) => {
      setPreview(previewResult);
      recordOperation({
        projectId: project?.id,
        message: "已生成自然语言变更预览",
        result: { scope_id: scope?.id, nodes: previewResult.nodes.length },
      });
    },
    onError: (error) => {
      message.error(error.message);
      recordOperation({
        projectId: project?.id,
        status: "failed",
        message: "生成自然语言变更预览失败",
        error: error.message,
        result: { scope_id: scope?.id },
      });
    },
  });
  const applyPreviewMutation = useMutation({
    mutationFn: () =>
      api.saveGraph(scope!.id, {
        nodes: preview!.nodes,
        edges: preview!.edges,
        reason: `AI 重设计：${instruction}`,
      }),
    onSuccess: () => {
      setPreview(undefined);
      setInstruction("");
      void queryClient.invalidateQueries({ queryKey: ["graph", scope?.id] });
      void queryClient.invalidateQueries({ queryKey: ["scopes", project?.id] });
      message.success("重设计已应用，受影响的子设计已标记过期");
      recordOperation({
        projectId: project?.id,
        message: "自然语言重设计已应用",
        result: { scope_id: scope?.id },
      });
    },
    onError: (error) => {
      message.error(error.message);
      recordOperation({
        projectId: project?.id,
        status: "failed",
        message: "应用自然语言重设计失败",
        error: error.message,
        result: { scope_id: scope?.id },
      });
    },
  });
  const implementationMutation = useMutation({
    mutationFn: () => api.previewImplementation(scope!.id),
    onSuccess: (run) => {
      setImplementation(run);
      recordOperation({
        projectId: project?.id,
        message: "组件实现计划已生成",
        result: { scope_id: scope?.id, run_id: run.id },
      });
    },
    onError: (error) => {
      message.error(error.message);
      recordOperation({
        projectId: project?.id,
        status: "failed",
        message: "生成组件实现计划失败",
        error: error.message,
        result: { scope_id: scope?.id },
      });
    },
  });
  const approveImplementation = useMutation({
    mutationFn: () => api.approveImplementation(implementation!.id),
    onSuccess: () => {
      message.success("实现任务已启动");
      setImplementation(undefined);
      void queryClient.invalidateQueries({ queryKey: ["jobs"] });
      recordOperation({
        projectId: project?.id,
        message: "组件实现任务已批准启动",
        result: { scope_id: scope?.id },
      });
    },
    onError: (error) => {
      message.error(error.message);
      recordOperation({
        projectId: project?.id,
        status: "failed",
        message: "批准组件实现失败",
        error: error.message,
        result: { scope_id: scope?.id },
      });
    },
  });
  const restoreMutation = useMutation({
    mutationFn: (revisionId: string) =>
      api.restoreRevision(scope!.id, revisionId),
    onSuccess: () => {
      setHistoryOpen(false);
      void queryClient.invalidateQueries({ queryKey: ["graph", scope?.id] });
      void queryClient.invalidateQueries({ queryKey: ["scopes", project?.id] });
      void queryClient.invalidateQueries({ queryKey: ["revisions", scope?.id] });
      message.success("历史版本已恢复为新的待确认版本");
      recordOperation({
        projectId: project?.id,
        message: "已恢复设计历史版本",
        result: { scope_id: scope?.id },
      });
    },
    onError: (error) => {
      message.error(error.message);
      recordOperation({
        projectId: project?.id,
        status: "failed",
        message: "恢复设计历史版本失败",
        error: error.message,
        result: { scope_id: scope?.id },
      });
    },
  });
  const isRootScope = scope?.depth === 0;
  const layerOptions = (graphQuery.data?.nodes ?? [])
    .filter((node) => isArchitectureLayerNode(node))
    .map((node) => ({ value: node.node_key, label: node.label }));
  const selectedRole = selectedNode ? getArchitectureRole(selectedNode) : undefined;
  const setArchitectureRole = (role: "layer" | "module") => {
    if (!selectedNode) return;
    const nextDetails = { ...selectedNode.details, architecture_role: role };
    updateNode({
      details: nextDetails,
      parent_node_id: role === "layer"
        ? undefined
        : selectedNode.parent_node_id
          ?? layerOptions.find((option) => option.value !== selectedNode.node_key)?.value,
      has_children: true,
    });
  };

  if (!project) {
    return (
      <aside className="inspector inspector--welcome">
        <div className="welcome-orb"><NodeIndexOutlined /></div>
        <Typography.Title level={4}>从一个项目目标开始</Typography.Title>
        <Typography.Paragraph type="secondary">
          新建或导入项目后，AutoDemand 会先明确需求，再逐层设计架构。
        </Typography.Paragraph>
      </aside>
    );
  }

  if (!hasProvider && !scope) {
    return (
      <aside className="inspector">
        <div className="inspector-title">开始之前</div>
        <Alert
          type="warning"
          showIcon
          message="尚未配置大模型"
          description="添加 OpenAI 兼容的 Base URL、API Key 和模型名称后才能生成设计。"
          action={<Button onClick={onSettings}>立即配置</Button>}
        />
      </aside>
    );
  }

  if (!scope) {
    const hasIntake = Boolean(intakeQuery.data?.brief);
    return (
      <aside className="inspector">
        <div className="inspector-title">项目启动</div>
        <div className="project-summary">
          <span>目标</span>
          <p>{project.goal}</p>
        </div>
        {intakeQuery.isLoading ? (
          <Spin />
        ) : hasIntake ? (
          <>
            <Alert type="success" showIcon message="项目简报与实施计划已准备好" />
            <Typography.Paragraph className="brief-preview">
              {String(intakeQuery.data?.brief?.summary ?? "")}
            </Typography.Paragraph>
            <Button
              type="primary"
              block
              icon={<NodeIndexOutlined />}
              loading={rootMutation.isPending}
              onClick={() => rootMutation.mutate()}
            >
              生成顶层架构
            </Button>
          </>
        ) : (
          <Button
            type="primary"
            block
            icon={<RobotOutlined />}
            loading={intakeMutation.isPending}
            onClick={() => intakeMutation.mutate()}
          >
            细化需求并制定计划
          </Button>
        )}
      </aside>
    );
  }

  return (
    <aside className="inspector">
      <div className="inspector-title">
        属性与助手
        <Tag>{designStatusLabels[scope.status]}</Tag>
      </div>
      {!hasProvider && (
        <Alert
          type="warning"
          showIcon
          message="未配置模型，仍可手工编辑和确认设计"
          action={<Button size="small" onClick={onSettings}>配置</Button>}
          className="form-alert"
        />
      )}
      {selectedNode ? (
        <section className="inspector-section">
          <label>名称</label>
          <Input
            value={selectedNode.label}
            onChange={(event) => updateNode({ label: event.target.value })}
          />
          <label>类型</label>
          <Select
            value={selectedNode.kind}
            options={nodeKinds}
            onChange={(kind) => updateNode({ kind })}
          />
          {isRootScope && selectedRole && (
            <>
              <label>架构角色</label>
              <Select
                value={selectedRole}
                options={[
                  { value: "layer", label: architectureRoleLabels.layer },
                  { value: "module", label: architectureRoleLabels.module },
                ]}
                onChange={setArchitectureRole}
              />
              {selectedRole === "module" && (
                <>
                  <label>所属层</label>
                  <Select
                    value={selectedNode.parent_node_id}
                    options={layerOptions.filter(
                      (option) => option.value !== selectedNode.node_key,
                    )}
                    placeholder="选择模块所属架构层"
                    onChange={(parent_node_id) => updateNode({ parent_node_id })}
                  />
                </>
              )}
            </>
          )}
          <label>职责说明</label>
          <Input.TextArea
            rows={5}
            value={selectedNode.description}
            onChange={(event) => updateNode({ description: event.target.value })}
          />
          <Descriptions size="small" column={1}>
            <Descriptions.Item label="节点键">
              {selectedNode.node_key}
            </Descriptions.Item>
            <Descriptions.Item label="可继续细化">
              {selectedNode.has_children ? "是" : "尚未标记"}
            </Descriptions.Item>
            {scope.depth === 0 && (
              <Descriptions.Item label="架构层级">
                {selectedRole === "layer"
                  ? architectureRoleLabels.layer
                  : architectureLayerLabels[getArchitectureLayer(selectedNode)]}
              </Descriptions.Item>
            )}
          </Descriptions>
        </section>
      ) : (
        <Alert type="info" message="选择画布节点后可编辑其属性，双击可进入下一层。" />
      )}

      <Divider />
      <section className="inspector-section">
        <label>用自然语言调整当前层</label>
        <Input.TextArea
          rows={4}
          value={instruction}
          onChange={(event) => setInstruction(event.target.value)}
          placeholder="例如：将鉴权能力拆成独立服务，并补充审计日志数据流"
        />
        <Button
          block
          icon={<ExperimentOutlined />}
          loading={redesignMutation.isPending}
          disabled={!hasProvider || !instruction.trim()}
          onClick={() => redesignMutation.mutate(undefined)}
        >
          生成变更预览
        </Button>
        {preview && (
          <div className="redesign-preview">
            <strong>{preview.name}</strong>
            <p>{preview.summary}</p>
            <span>{preview.nodes.length} 个节点 · {preview.edges.length} 条关系</span>
            <Space>
              <Button size="small" onClick={() => setPreview(undefined)}>放弃</Button>
              <Button
                size="small"
                type="primary"
                loading={applyPreviewMutation.isPending}
                onClick={() => applyPreviewMutation.mutate()}
              >
                应用变更
              </Button>
            </Space>
          </div>
        )}
      </section>

      <div className="inspector-actions">
        <Button
          block
          icon={<HistoryOutlined />}
          onClick={() => setHistoryOpen(true)}
        >
          版本历史
        </Button>
        <Button
          block
          icon={<CheckOutlined />}
          loading={approveMutation.isPending}
          disabled={scope.status === "approved" || scope.status === "implemented"}
          onClick={() =>
            modal.confirm({
              title: "确认当前设计？",
              content: "确认后可继续细化或生成实现计划。后续修改会创建新版本。",
              onOk: () => approveMutation.mutateAsync(),
            })
          }
        >
          确认当前设计
        </Button>
        <Button
          block
          type="primary"
          icon={<CodeOutlined />}
          loading={implementationMutation.isPending}
          disabled={!hasProvider || scope.status !== "approved"}
          onClick={() => implementationMutation.mutate()}
        >
          预览组件实现
        </Button>
      </div>

      <Modal
        title="设计版本历史"
        open={historyOpen}
        footer={null}
        onCancel={() => setHistoryOpen(false)}
      >
        <List
          loading={revisionsQuery.isLoading}
          dataSource={revisionsQuery.data ?? []}
          locale={{ emptyText: "尚无历史版本" }}
          renderItem={(revision) => (
            <List.Item
              actions={[
                <Button
                  key="restore"
                  size="small"
                  loading={restoreMutation.isPending}
                  onClick={() =>
                    modal.confirm({
                      title: `恢复版本 v${revision.revision}？`,
                      content: "当前设计会先保存，再以所选快照创建一个新的待确认版本。",
                      onOk: () => restoreMutation.mutateAsync(revision.id),
                    })
                  }
                >
                  恢复
                </Button>,
              ]}
            >
              <List.Item.Meta
                title={`v${revision.revision} · ${localizeRevisionReason(
                  revision.reason,
                )}`}
                description={`${revision.snapshot.nodes.length} 个节点 · ${new Date(
                  revision.created_at,
                ).toLocaleString()}`}
              />
            </List.Item>
          )}
        />
      </Modal>

      <Modal
        title="确认组件实现"
        open={Boolean(implementation)}
        onCancel={() => setImplementation(undefined)}
        okText="批准写入并验证"
        cancelText="暂不实现"
        confirmLoading={approveImplementation.isPending}
        onOk={() => approveImplementation.mutate()}
        width={700}
      >
        {implementation && (
          <div className="implementation-preview">
            <Alert type="warning" showIcon message="批准后将写入目标项目，并在验证通过后提交 Git。" />
            <Typography.Paragraph>{implementation.summary}</Typography.Paragraph>
            <strong>文件变更</strong>
            {implementation.plan.files.map((file) => (
              <div className="file-change" key={file.path}>
                <Tag>{localizeFileAction(file.action)}</Tag>{file.path}
              </div>
            ))}
            <strong>验证命令</strong>
            <pre>{implementation.plan.commands.join("\n") || "无"}</pre>
          </div>
        )}
      </Modal>
    </aside>
  );
}
