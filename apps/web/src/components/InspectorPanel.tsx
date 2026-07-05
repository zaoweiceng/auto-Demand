import {
  CheckOutlined,
  CodeOutlined,
  ExperimentOutlined,
  HistoryOutlined,
  NodeIndexOutlined,
  ReloadOutlined,
  RobotOutlined,
} from "@ant-design/icons";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Alert,
  App,
  Button,
  Collapse,
  Descriptions,
  Divider,
  Input,
  InputNumber,
  List,
  Modal,
  Select,
  Space,
  Spin,
  Tag,
  Tooltip,
  Typography,
} from "antd";
import { useEffect, useState } from "react";

import { api } from "../api";
import {
  architectureLayerLabels,
  architectureRoleLabels,
  designStatusLabels,
} from "../localization";
import { recordOperation } from "../operationLog";
import { useWorkspaceStore } from "../store";
import type {
  DesignScope,
  ImplementationBatch,
  NodeKind,
  Project,
  RepositoryAnalysis,
} from "../types";
import {
  getArchitectureLayer,
  getArchitectureRole,
  isArchitectureLayerNode,
} from "../utils/layout";
import { ProjectOverviewTabs } from "./ProjectOverviewTabs";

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
  { value: "variable", label: "变量定义" },
];

const implementationStatusLabels: Record<string, string> = {
  not_started: "尚未实现",
  up_to_date: "实现已同步",
  changes_pending: "存在待实现变更",
  running: "正在实现",
  failed: "实现失败",
};

interface Props {
  project?: Project;
  scope?: DesignScope;
  scopes?: DesignScope[];
  repositoryAnalysis?: RepositoryAnalysis;
  hasProvider: boolean;
  onImplementationStarted?: () => void;
  onSettings: () => void;
}

export function InspectorPanel({
  project,
  scope,
  scopes = [],
  repositoryAnalysis,
  hasProvider,
  onImplementationStarted,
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
  const [implementationModalOpen, setImplementationModalOpen] = useState(false);
  const [implementationInstruction, setImplementationInstruction] = useState("");
  const [historyOpen, setHistoryOpen] = useState(false);
  const [retryExpansionDepth, setRetryExpansionDepth] = useState(32);
  const analysisLocked = Boolean(
    project?.kind === "existing" &&
      repositoryAnalysis &&
      repositoryAnalysis.status !== "completed",
  );
  const retryRepositoryAnalysis = useMutation({
    mutationFn: () =>
      api.retryRepositoryAnalysis(
        repositoryAnalysis!.id,
        repositoryAnalysis!.failed_branches
          .map((branch) => branch.branch_id)
          .filter((value): value is string => Boolean(value)),
      ),
    onSuccess: () => {
      message.success("仓库解析已重新启动");
      void queryClient.invalidateQueries({
        queryKey: ["repositoryAnalysis", project?.id],
      });
    },
    onError: (error) => message.error(error.message),
  });

  const intakeQuery = useQuery({
    queryKey: ["intake", project?.id],
    queryFn: () => api.latestIntake(project!.id),
    enabled: Boolean(project),
  });
  const revisionsQuery = useQuery({
    queryKey: ["changeSets", project?.id],
    queryFn: () => api.changeSets(project!.id),
    enabled: Boolean(project && historyOpen),
  });
  const implementationBatchQuery = useQuery({
    queryKey: ["implementationBatch", scope?.id],
    queryFn: () => api.scopeImplementationBatch(scope!.id),
    enabled: Boolean(scope),
    refetchInterval: 5_000,
  });
  const implementationBatch = implementationBatchQuery.data ?? undefined;
  const planRevisionsQuery = useQuery({
    queryKey: ["changeSetPlanRevisions", project?.current_change_set_id],
    queryFn: () =>
      api.changeSetPlanRevisions(project!.current_change_set_id!),
    enabled: Boolean(
      project?.current_change_set_id && implementationModalOpen,
    ),
  });
  const graphQuery = useQuery({
    queryKey: ["graph", scope?.id],
    queryFn: () => api.graph(scope!.id),
    enabled: Boolean(scope && scope.depth === 0),
  });
  const expansionsQuery = useQuery({
    queryKey: ["expansions", project?.id],
    queryFn: () => api.expansions(project!.id),
    enabled: Boolean(project && scope),
    refetchInterval: 3_000,
  });
  const latestExpansion = expansionsQuery.data?.find(
    (item) => item.root_scope_id === scope?.id,
  );
  const relatedExpansionScopeIds = new Set<string>();
  if (scope) {
    relatedExpansionScopeIds.add(scope.id);
    const scopesByParent = new Map<string, DesignScope[]>();
    const scopesById = new Map(scopes.map((item) => [item.id, item]));
    for (const item of scopes) {
      if (!item.parent_scope_id) continue;
      const siblings = scopesByParent.get(item.parent_scope_id) ?? [];
      siblings.push(item);
      scopesByParent.set(item.parent_scope_id, siblings);
    }
    let parentId = scope.parent_scope_id;
    // 防御父链环形数据，避免 while 遍历死循环。
    const visitedParents = new Set<string>();
    while (parentId && !visitedParents.has(parentId)) {
      visitedParents.add(parentId);
      relatedExpansionScopeIds.add(parentId);
      parentId = scopesById.get(parentId)?.parent_scope_id;
    }
    const pending = [scope.id];
    while (pending.length) {
      const current = pending.pop()!;
      for (const child of scopesByParent.get(current) ?? []) {
        if (relatedExpansionScopeIds.has(child.id)) continue;
        relatedExpansionScopeIds.add(child.id);
        pending.push(child.id);
      }
    }
  }
  const blockingExpansion = expansionsQuery.data?.find(
    (item) =>
      item.status !== "completed" &&
      relatedExpansionScopeIds.has(item.root_scope_id),
  );
  const expansionBlocksImplementation = Boolean(
    blockingExpansion,
  );
  const latestExpansionId = latestExpansion?.id;
  const latestExpansionMaxDepth = latestExpansion?.max_depth;
  useEffect(() => {
    if (!latestExpansionMaxDepth) return;
    setRetryExpansionDepth(
      Math.min(128, Math.max(latestExpansionMaxDepth + 8, 32)),
    );
  }, [latestExpansionId, latestExpansionMaxDepth]);
  const retryExpansionMutation = useMutation({
    mutationFn: () =>
      api.retryExpansion(latestExpansion!.id, {
        max_depth: retryExpansionDepth,
        node_limit: Math.max(latestExpansion!.node_limit, 1000),
      }),
    onSuccess: () => {
      message.success(`已按最大深度 ${retryExpansionDepth} 重新启动递归设计`);
      void queryClient.invalidateQueries({
        queryKey: ["expansions", project?.id],
      });
      void queryClient.invalidateQueries({ queryKey: ["jobs", project?.id] });
    },
    onError: (error) => message.error(error.message),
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
      message.success(
        scope?.depth === 0
          ? "顶层设计已确认，正在递归生成子组件"
          : "当前设计已确认，正在递归生成并自动确认所有子组件",
      );
      void queryClient.invalidateQueries({ queryKey: ["scopes", project?.id] });
      void queryClient.invalidateQueries({ queryKey: ["graph", scope?.id] });
      void queryClient.invalidateQueries({
        queryKey: ["expansions", project?.id],
      });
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
    mutationFn: async () => {
      const changeSet = await api.previewChangeSet(project!.id, {
        scope_id: scope!.id,
        nodes: preview!.nodes,
        edges: preview!.edges,
        instruction,
        source: "natural_language",
      });
      return api.applyChangeSet(changeSet.id);
    },
    onSuccess: () => {
      setPreview(undefined);
      setInstruction("");
      void queryClient.invalidateQueries({ queryKey: ["graph", scope?.id] });
      void queryClient.invalidateQueries({ queryKey: ["scopes", project?.id] });
      void queryClient.invalidateQueries({ queryKey: ["changeSets", project?.id] });
      void queryClient.invalidateQueries({ queryKey: ["projects"] });
      message.success("重设计变更集已应用，受影响的子设计已标记过期");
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
  useEffect(() => {
    setImplementationModalOpen(false);
    setImplementationInstruction("");
  }, [scope?.id]);
  const implementationBatchMutation = useMutation<
    ImplementationBatch,
    Error,
    { scopeId: string; instruction: string }
  >({
    mutationFn: ({ scopeId, instruction: requestedInstruction }) =>
      api.previewImplementationBatch(scopeId, requestedInstruction),
    onSuccess: (batch) => {
      queryClient.setQueryData(
        ["implementationBatch", batch.root_scope_id],
        batch,
      );
      setImplementationInstruction("");
      void queryClient.invalidateQueries({ queryKey: ["jobs", project?.id] });
      if (batch.status === "planning") {
        message.success("递归实现计划生成已加入任务队列");
      } else {
        setImplementationModalOpen(true);
        message.success(`已生成 ${batch.tasks.length} 个递归实现计划`);
      }
    },
    onError: (error) => message.error(error.message),
  });
  const retryImplementationBatchPreview = useMutation({
    mutationFn: () =>
      api.retryImplementationBatchPreview(
        implementationBatch!.id,
        implementationInstruction,
      ),
    onSuccess: (batch) => {
      queryClient.setQueryData(
        ["implementationBatch", batch.root_scope_id],
        batch,
      );
      void queryClient.invalidateQueries({ queryKey: ["jobs", project?.id] });
      message.success("递归实现计划已重新加入生成队列");
    },
    onError: (error) => message.error(error.message),
  });
  const retryImplementationBatchTasks = useMutation({
    mutationFn: () =>
      api.retryImplementationBatchTasks(implementationBatch!.id),
    onSuccess: (batch) => {
      queryClient.setQueryData(
        ["implementationBatch", batch.root_scope_id],
        batch,
      );
      void queryClient.invalidateQueries({ queryKey: ["jobs", project?.id] });
      message.success("失败任务已重新加入队列");
    },
    onError: (error) => message.error(error.message),
  });
  const selectBatchBoundarySolution = useMutation({
    mutationFn: ({
      runId,
      optionId,
    }: {
      runId: string;
      optionId: string;
    }) =>
      api.selectImplementationRepairSolution(runId, {
        option_id: optionId,
      }),
    onSuccess: () => {
      onImplementationStarted?.();
      void queryClient.invalidateQueries({
        queryKey: ["implementationBatch"],
      });
      void queryClient.invalidateQueries({ queryKey: ["jobs", project?.id] });
      void queryClient.invalidateQueries({
        queryKey: ["implementationWorkbench", project?.id],
      });
      void queryClient.invalidateQueries({
        queryKey: ["actionRequests", project?.id],
      });
      message.success("边界处理方案已受理");
    },
    onError: (error) => message.error(error.message),
  });
  const approveImplementationBatch = useMutation({
    mutationFn: () => api.approveImplementationBatch(implementationBatch!.id),
    onSuccess: (batch) => {
      queryClient.setQueryData(
        ["implementationBatch", batch.root_scope_id],
        batch,
      );
      setImplementationModalOpen(false);
      onImplementationStarted?.();
      void queryClient.invalidateQueries({ queryKey: ["jobs", project?.id] });
      void queryClient.invalidateQueries({
        queryKey: ["implementationWorkbench", project?.id],
      });
      message.success("递归实现批次已提交执行队列");
    },
    onError: (error) => message.error(error.message),
  });
  const approveImplementationBatchScope = useMutation({
    mutationFn: (scopeId: string) =>
      api.approveImplementationBatchScope(implementationBatch!.id, scopeId),
    onSuccess: (batch) => {
      queryClient.setQueryData(
        ["implementationBatch", batch.root_scope_id],
        batch,
      );
      onImplementationStarted?.();
      void queryClient.invalidateQueries({ queryKey: ["jobs", project?.id] });
      void queryClient.invalidateQueries({
        queryKey: ["implementationWorkbench", project?.id],
      });
      message.success("该层级及依赖子任务已提交执行队列");
    },
    onError: (error) => message.error(error.message),
  });
  const regenerateBatchScope = useMutation({
    mutationFn: (scopeId: string) =>
      api.regenerateImplementationBatchScope(
        implementationBatch!.id,
        scopeId,
        implementationInstruction,
      ),
    onSuccess: (batch) => {
      queryClient.setQueryData(
        ["implementationBatch", batch.root_scope_id],
        batch,
      );
      setImplementationInstruction("");
      message.success("该层级的实现计划已重新生成");
    },
    onError: (error) => message.error(error.message),
  });
  const checkoutPlanRevision = useMutation({
    mutationFn: api.checkoutChangeSetPlan,
    onSuccess: (batch) => {
      queryClient.setQueryData(
        ["implementationBatch", batch.root_scope_id],
        batch,
      );
      void queryClient.invalidateQueries({
        queryKey: ["changeSetPlanRevisions", project?.current_change_set_id],
      });
      message.success("实现计划已切换；从该版本重新生成会形成新分支");
    },
    onError: (error) => message.error(error.message),
  });
  const generateImplementation = (requestedInstruction = "") => {
    if (!scope) return;
    implementationBatchMutation.mutate({
      scopeId: scope.id,
      instruction: requestedInstruction,
    });
  };
  const restoreMutation = useMutation({
    mutationFn: (changeSetId: string) =>
      api.checkoutChangeSet(project!.id, changeSetId),
    onSuccess: () => {
      setHistoryOpen(false);
      void queryClient.invalidateQueries({ queryKey: ["graph", scope?.id] });
      void queryClient.invalidateQueries({ queryKey: ["scopes", project?.id] });
      void queryClient.invalidateQueries({ queryKey: ["changeSets", project?.id] });
      void queryClient.invalidateQueries({ queryKey: ["projects"] });
      message.success("已切换到所选项目版本；从这里继续修改会自动创建分支");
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
  const batchDraft = implementationBatch?.status === "draft";
  const batchPlanning = implementationBatch?.status === "planning";
  const batchFailed = implementationBatch?.status === "failed" || implementationBatch?.status === "blocked";
  const batchHasBoundaryBlocker = Boolean(
    implementationBatch?.tasks.some((task) =>
      ["waiting_solution", "solution_planning", "waiting_project_action"].includes(
        task.run.stage,
      ),
    ),
  );
  const batchCoordinationConflicts = (
    implementationBatch?.impact_analysis.coordination_conflicts ?? []
  ).map(String);
  const batchHasCoordinationConflicts = batchCoordinationConflicts.length > 0;
  const batchSerializedWritePaths = (
    implementationBatch?.impact_analysis.serialized_write_paths ?? []
  ).map(String);
  const batchSubmitted = Boolean(
    implementationBatch &&
      ["queued", "running", "blocked"].includes(implementationBatch.status),
  );
  const effectiveImplementationStatus =
    scope?.status === "implemented"
      ? "up_to_date"
      : scope?.implementation_status || "not_started";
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

  if (
    !hasProvider &&
    !scope &&
    !(project.kind === "existing" && repositoryAnalysis)
  ) {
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
    if (project.kind === "existing" && repositoryAnalysis) {
      return (
        <aside className="inspector">
          <div className="inspector-title">仓库解析</div>
          <Alert
            type={
              repositoryAnalysis.status === "failed" ||
              repositoryAnalysis.status === "interrupted"
                ? "warning"
                : "info"
            }
            showIcon
            message={repositoryAnalysis.message}
            description={
              <>
                <p>
                  进度 {repositoryAnalysis.progress}% · 已处理{" "}
                  {repositoryAnalysis.processed_files}/{repositoryAnalysis.total_files}{" "}
                  个文件 · 识别 {repositoryAnalysis.discovered_nodes} 个结构节点
                </p>
                {repositoryAnalysis.status === "waiting_for_model" && (
                  <Button type="primary" onClick={onSettings}>
                    配置大模型并继续
                  </Button>
                )}
                {(repositoryAnalysis.status === "failed" ||
                  repositoryAnalysis.status === "interrupted") && (
                  <Button
                    type="primary"
                    loading={retryRepositoryAnalysis.isPending}
                    onClick={() => retryRepositoryAnalysis.mutate()}
                  >
                    重试仓库解析
                  </Button>
                )}
              </>
            }
          />
        </aside>
      );
    }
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
        <Space size={4}>
          <Tag>{designStatusLabels[scope.status]}</Tag>
          <Tag color={effectiveImplementationStatus === "changes_pending" ? "orange" : undefined}>
            {implementationStatusLabels[effectiveImplementationStatus]}
          </Tag>
        </Space>
      </div>
      {analysisLocked && repositoryAnalysis && (
        <Alert
          className="form-alert"
          type={
            repositoryAnalysis.status === "failed" ||
            repositoryAnalysis.status === "interrupted"
              ? "warning"
              : "info"
          }
          showIcon
          message={repositoryAnalysis.message}
          description={
            <Space direction="vertical" size={6}>
              <span>
                进度 {repositoryAnalysis.progress}% · 已处理{" "}
                {repositoryAnalysis.processed_files}/{repositoryAnalysis.total_files}{" "}
                个文件 · 当前结构只读
              </span>
              {repositoryAnalysis.status === "waiting_for_model" && (
                <Button size="small" type="primary" onClick={onSettings}>
                  配置大模型并继续
                </Button>
              )}
              {(repositoryAnalysis.status === "failed" ||
                repositoryAnalysis.status === "interrupted") && (
                <Button
                  size="small"
                  type="primary"
                  loading={retryRepositoryAnalysis.isPending}
                  onClick={() => retryRepositoryAnalysis.mutate()}
                >
                  重试解析
                </Button>
              )}
            </Space>
          }
        />
      )}
      {project.kind === "existing" &&
        repositoryAnalysis?.status === "completed" && (
          <Alert
            className="form-alert"
            type="success"
            showIcon
            message="仓库解析完成，全部结构已确认"
          />
        )}
      {!hasProvider && (
        <Alert
          type="warning"
          showIcon
          message="未配置模型，仍可手工编辑和确认设计"
          action={<Button size="small" onClick={onSettings}>配置</Button>}
          className="form-alert"
        />
      )}
      {isRootScope && (
        <section className="inspector-section inspector-section--overview">
          <ProjectOverviewTabs projectId={project.id} />
        </section>
      )}
      {latestExpansion && (
        <Alert
          className="form-alert"
          type={latestExpansion.status === "failed" ? "warning" : "info"}
          showIcon
          message={`递归设计：${designStatusLabels[
            latestExpansion.status === "completed"
              ? "approved"
              : latestExpansion.status === "failed"
                ? "failed"
                : "implementing"
          ]}`}
          description={
            <div className="expansion-status">
              <span>
                已累计生成 {latestExpansion.generated_scopes} 个子级，最近处理{" "}
                {latestExpansion.processed_nodes} 个节点；最大深度{" "}
                {latestExpansion.max_depth}
                {latestExpansion.auto_approve_descendants
                  ? "；本分支完成后会自动确认全部子组件"
                  : ""}
              </span>
              {latestExpansion.failed_branches.slice(0, 3).map((branch, index) => (
                <small key={`${String(branch.node_key)}-${index}`}>
                  {String(branch.label ?? branch.node_key ?? "未知分支")}：
                  {String(branch.error ?? "生成失败")}
                </small>
              ))}
              {latestExpansion.status === "failed" && (
                <Space.Compact block>
                  <InputNumber
                    min={1}
                    max={128}
                    value={retryExpansionDepth}
                    addonBefore="最大深度"
                    onChange={(value) =>
                      value !== null && setRetryExpansionDepth(Number(value))
                    }
                  />
                  <Button
                    type="primary"
                    icon={<ReloadOutlined />}
                    loading={retryExpansionMutation.isPending}
                    onClick={() => retryExpansionMutation.mutate()}
                  >
                    重试
                  </Button>
                </Space.Compact>
              )}
            </div>
          }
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
        {implementationBatchMutation.isPending && (
          <Alert
            type="info"
            showIcon
            message="正在生成递归实现批次"
            description="模型正在分析设计变更和子树依赖，并为各层级生成独立实现计划。"
          />
        )}
        {implementationBatch && !implementationBatchMutation.isPending && (
          <div className="implementation-staged">
            <div>
              <strong>
                {implementationBatch.status === "draft"
                  ? "已暂存递归实现批次"
                  : implementationBatch.status === "planning"
                    ? "正在生成递归实现计划"
                    : implementationBatch.status === "failed"
                      ? "递归实现计划生成失败"
                  : implementationBatch.status === "completed"
                    ? "递归实现已完成"
                    : implementationBatch.status === "blocked"
                      ? "递归实现部分受阻"
                      : "递归实现已提交"}
              </strong>
              <span>{implementationBatch.tasks.length} 个层级任务</span>
            </div>
            <Typography.Paragraph>
              {implementationBatch.impact_analysis.summary || "递归实现当前设计子树"}
            </Typography.Paragraph>
            <Space wrap>
              <Button size="small" onClick={() => setImplementationModalOpen(true)}>
                {batchFailed ? "查看失败与修复" : "查看任务树"}
              </Button>
              {batchFailed && (
                <>
                  <Button
                    size="small"
                    loading={retryImplementationBatchTasks.isPending}
                    onClick={() => retryImplementationBatchTasks.mutate()}
                  >
                    重试失败任务
                  </Button>
                  <Button
                    size="small"
                    type="primary"
                    loading={retryImplementationBatchPreview.isPending}
                    onClick={() => retryImplementationBatchPreview.mutate()}
                  >
                    重新生成计划
                  </Button>
                </>
              )}
              {batchDraft && (
                <Button
                  size="small"
                  type="primary"
                  loading={approveImplementationBatch.isPending}
                  onClick={() => approveImplementationBatch.mutate()}
                >
                  确认整批实现
                </Button>
              )}
            </Space>
          </div>
        )}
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
          disabled={
            analysisLocked ||
            scope.status === "implementing" ||
            scope.status === "approved" ||
            scope.status === "implemented"
          }
          onClick={() =>
            modal.confirm({
              title: "确认当前设计？",
              content:
                scope.depth === 0
                  ? "确认后会在后台递归生成子组件，直到核心函数层。顶层确认不会自动确认生成的子级，仍需人工复核。"
                  : "确认后会在后台继续递归生成该分支的子组件，直到核心函数层，并自动确认该分支下所有已生成和新生成的子组件。",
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
          loading={implementationBatchMutation.isPending}
          disabled={
            analysisLocked ||
            !hasProvider ||
            !["approved", "implemented"].includes(scope.status) ||
            scope.status === "implementing" ||
            approveMutation.isPending ||
            expansionBlocksImplementation ||
            batchPlanning ||
            batchSubmitted ||
            (scope.status === "implemented" &&
              effectiveImplementationStatus === "up_to_date" &&
              !batchFailed)
          }
          title={
            expansionBlocksImplementation
              ? "递归细化完成后才能预览实现"
              : scope.status === "implemented" &&
                  effectiveImplementationStatus === "up_to_date" &&
                  !batchFailed
                ? "当前设计已全部实现，无需再次预览"
                : undefined
          }
          onClick={() => generateImplementation()}
        >
          {batchSubmitted
            ? "递归实现已提交"
            : batchPlanning
              ? "正在生成递归实现计划"
            : expansionBlocksImplementation
              ? "等待递归细化完成"
            : implementationBatchMutation.isPending
              ? "正在生成递归实现计划"
            : batchFailed
              ? "重新预览递归实现"
              : scope.status === "implemented" &&
                  effectiveImplementationStatus === "up_to_date"
                ? "当前设计已全部实现"
                : effectiveImplementationStatus === "changes_pending"
                  ? "预览增量递归实现"
                  : "预览递归实现"}
        </Button>
      </div>

      <Modal
        title="项目版本树"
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
                      title: `切换到“${revision.summary}”？`,
                      content: "项目设计树将切换到该快照；从历史版本继续修改会形成新分支。",
                      onOk: () => restoreMutation.mutateAsync(revision.id),
                    })
                  }
                >
                  恢复
                </Button>,
              ]}
            >
              <List.Item.Meta
                title={`${revision.summary} · ${
                  project.current_change_set_id === revision.id
                    ? "当前版本"
                    : revision.status === "applied"
                      ? "历史分支"
                      : "草稿"
                }`}
                description={`${revision.source} · ${revision.parent_id ? `父版本 ${revision.parent_id.slice(0, 8)}` : "根版本"} · ${revision.impact_analysis.affected?.length ?? 0} 个受影响层级 · ${new Date(
                  revision.created_at,
                ).toLocaleString()}`}
              />
            </List.Item>
          )}
        />
      </Modal>

      <Modal
        title="组件实现计划"
        open={implementationModalOpen}
        onCancel={() => setImplementationModalOpen(false)}
        footer={[
          <Button key="discard" onClick={() => setImplementationModalOpen(false)}>
            {batchDraft ? "暂存实现" : "关闭"}
          </Button>,
          ...(implementationBatch && batchDraft
            ? [
                <Button
                  key="approve-batch"
                  type="primary"
                  disabled={batchHasBoundaryBlocker || batchHasCoordinationConflicts}
                  loading={approveImplementationBatch.isPending}
                  onClick={() => approveImplementationBatch.mutate()}
                >
                  {batchHasBoundaryBlocker || batchHasCoordinationConflicts
                    ? "先协调计划"
                    : "确认整批实现"}
                </Button>,
              ]
            : []),
          ...(implementationBatch && batchFailed
            ? [
                <Button
                  key="retry-preview"
                  type="primary"
                  loading={retryImplementationBatchPreview.isPending}
                  onClick={() => retryImplementationBatchPreview.mutate()}
                >
                  按修改意见重新生成
                </Button>,
              ]
            : []),
        ]}
        width={700}
      >
        {implementationBatch ? (
          <div className="implementation-preview">
            <Alert
              type={
                batchFailed ? "error" : batchPlanning ? "info" : "warning"
              }
              showIcon
              message={
                batchFailed
                  ? "递归实现计划生成失败；可输入修复意见后重新生成。"
                  : batchPlanning
                    ? "递归实现计划正在后台生成，完成后会显示所有层级任务。"
                    : batchHasBoundaryBlocker
                      ? "部分层级需要先选择边界处理方案；不受影响的独立分支可单独确认实施。"
                    : batchHasCoordinationConflicts
                      ? "计划中存在公共契约或依赖顺序冲突；可查看任务树后重生成相关计划或升级为项目级任务。"
                    : "批准后将按子层到父层执行；独立分支可继续，受失败子级影响的父级会等待。"
              }
            />
            {(planRevisionsQuery.data?.length ?? 0) > 0 && (
              <Collapse
                size="small"
                items={[
                  {
                    key: "plan-history",
                    label: `计划版本 ${planRevisionsQuery.data?.length ?? 0}`,
                    children: (
                      <List
                        size="small"
                        dataSource={planRevisionsQuery.data}
                        renderItem={(revision) => (
                          <List.Item
                            actions={[
                              <Button
                                key="checkout"
                                size="small"
                                disabled={
                                  implementationBatch.status !== "draft"
                                }
                                loading={checkoutPlanRevision.isPending}
                                onClick={() =>
                                  checkoutPlanRevision.mutate(revision.id)
                                }
                              >
                                切换
                              </Button>,
                            ]}
                          >
                            <List.Item.Meta
                              title={`计划 v${revision.revision}`}
                              description={`${revision.parent_id ? `父版本 ${revision.parent_id.slice(0, 8)}` : "根计划"} · ${revision.instruction || "初始生成"}`}
                            />
                          </List.Item>
                        )}
                      />
                    ),
                  },
                ]}
              />
            )}
            <Typography.Paragraph>
              {implementationBatch.impact_analysis.summary}
            </Typography.Paragraph>
            {batchHasCoordinationConflicts && (
              <Alert
                type="warning"
                showIcon
                message="实施前需要协调的公共契约或依赖冲突"
                description={batchCoordinationConflicts.join("、")}
              />
            )}
            {batchSerializedWritePaths.length > 0 && (
              <Alert
                type="info"
                showIcon
                message="共享文件写入已自动串行化"
                description={batchSerializedWritePaths.join("、")}
              />
            )}
            <strong>批次修改意见</strong>
            <Input.TextArea
              rows={3}
              value={implementationInstruction}
              disabled={batchSubmitted || batchPlanning}
              onChange={(event) => setImplementationInstruction(event.target.value)}
              placeholder={
                batchFailed
                  ? "输入失败修复意见，再点击重新生成计划"
                  : "输入针对某个层级计划的修改意见，再点击该任务的重新生成"
              }
            />
            <List
              dataSource={implementationBatch.tasks}
              renderItem={(task) => {
                const taskScope = implementationBatch.design_snapshot.scopes?.find(
                  (item) => item.scope_id === task.run.scope_id,
                );
                const reason = implementationBatch.impact_analysis.affected?.find(
                  (item) => item.scope_id === task.run.scope_id,
                )?.reason;
                const dependencies = implementationBatch.dependencies.filter(
                  (item) => item.implementation_id === task.run.id,
                ).length;
                const boundaryBlocked = [
                  "waiting_solution",
                  "solution_planning",
                  "waiting_project_action",
                ].includes(task.run.stage);
                const boundaryReason = String(
                  task.run.last_failure?.output ||
                    task.run.last_failure?.message ||
                    "",
                );
                return (
                  <List.Item
                    actions={
                      batchDraft
                        ? boundaryBlocked
                          ? task.run.stage !== "waiting_solution"
                            ? [
                                <Button key="boundary-pending" size="small" disabled>
                                  {task.run.stage === "waiting_project_action"
                                    ? "已升级处理"
                                    : "方案处理中"}
                                </Button>,
                              ]
                            : task.run.solution_options.map((option) => (
                                <Button
                                  key={option.id}
                                  size="small"
                                  type={
                                    option.action === "retry_scoped"
                                      ? "default"
                                      : "primary"
                                  }
                                  loading={
                                    selectBatchBoundarySolution.isPending &&
                                    selectBatchBoundarySolution.variables
                                      ?.runId === task.run.id &&
                                    selectBatchBoundarySolution.variables
                                      ?.optionId === option.id
                                  }
                                  disabled={
                                    selectBatchBoundarySolution.isPending &&
                                    selectBatchBoundarySolution.variables
                                      ?.runId === task.run.id &&
                                    selectBatchBoundarySolution.variables
                                      ?.optionId !== option.id
                                  }
                                  onClick={() =>
                                    selectBatchBoundarySolution.mutate({
                                      runId: task.run.id,
                                      optionId: option.id,
                                    })
                                  }
                                >
                                  {option.action === "upgrade_project"
                                    ? "升级项目任务"
                                    : option.action === "upgrade_contract"
                                      ? "升级契约任务"
                                      : option.action === "provision_environment"
                                        ? "全局环境准备"
                                        : option.action === "retry_scoped"
                                          ? "边界内重试"
                                          : option.title}
                                </Button>
                              ))
                          : [
                            task.run.job_id ? (
                              <Button key="approved" size="small" disabled>
                                已提交
                              </Button>
                            ) : (
                              <Button
                                key="approve-scope"
                                size="small"
                                type="primary"
                                loading={
                                  approveImplementationBatchScope.isPending &&
                                  approveImplementationBatchScope.variables ===
                                    task.run.scope_id
                                }
                                onClick={() =>
                                  approveImplementationBatchScope.mutate(
                                    task.run.scope_id,
                                  )
                                }
                              >
                                确认实施
                              </Button>
                            ),
                            <Button
                              key="regenerate"
                              size="small"
                              disabled={Boolean(task.run.job_id)}
                              loading={
                                regenerateBatchScope.isPending &&
                                regenerateBatchScope.variables === task.run.scope_id
                              }
                              onClick={() =>
                                regenerateBatchScope.mutate(task.run.scope_id)
                              }
                            >
                              重新生成
                            </Button>,
                          ]
                        : undefined
                    }
                  >
                    <List.Item.Meta
                      title={
                        <Tooltip title={task.run.plan.summary}>
                          <span>{`${taskScope?.name || task.run.summary} · ${
                            task.run.plan_type === "incremental" ? "增量" : "完整"
                          }计划`}</span>
                        </Tooltip>
                      }
                      description={
                        boundaryBlocked
                          ? `需要处理任务边界：${boundaryReason || task.run.summary}`
                          : `${reason || task.run.summary}；${
                              task.run.plan.files.length
                            } 个文件，${task.run.plan.validation.commands.length} 条命令，依赖 ${dependencies} 个子任务`
                      }
                    />
                  </List.Item>
                );
              }}
            />
          </div>
        ) : null}
      </Modal>
    </aside>
  );
}
