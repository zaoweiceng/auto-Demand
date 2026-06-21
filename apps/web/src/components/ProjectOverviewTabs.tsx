import {
  CheckOutlined,
  DeleteOutlined,
  EditOutlined,
  FileTextOutlined,
  PlusOutlined,
  SaveOutlined,
  ToolOutlined,
} from "@ant-design/icons";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Alert,
  App,
  Button,
  Checkbox,
  Collapse,
  Divider,
  Form,
  Input,
  List,
  Modal,
  Select,
  Space,
  Tabs,
  Tag,
  Typography,
} from "antd";
import { useEffect, useState } from "react";

import { api } from "../api";
import type {
  ProjectActionCatalogItem,
  ProjectActionRun,
  SharedCapability,
  TechnologyItem,
} from "../types";

interface Props {
  projectId: string;
}

const emptyShared = {
  stable_key: "",
  category: "other" as const,
  name: "",
  signature: "",
  summary: "",
  provider: "",
  source: "manual",
  status: "ready" as const,
  implementation_status: "planned" as const,
  details: {
    protocol: "",
    location: "",
    authentication: "",
    credential_ref: "",
    input_example: "",
    output_schema: "",
    structure: "",
    call_instructions: "",
    grpc_service: "",
    grpc_method: "",
    call_type: "unary",
    proto_contract: "",
    metadata: "",
    timeout_ms: 5000,
    retry_policy: "",
    graphql_operation: "",
    subscription_protocol: "",
    message_contract: "",
    event_direction: "",
    destination: "",
    consumer_group: "",
    delivery_semantics: "",
    key_pattern: "",
    data_contract: "",
    container: "",
    path_pattern: "",
    file_contract: "",
    function_runtime: "",
    package_name: "",
    initialization: "",
  },
};

const categoryOptions = [
  { value: "function", label: "项目函数" },
  { value: "interface", label: "组件接口" },
  { value: "api", label: "项目 API" },
  { value: "type", label: "公共类型" },
  { value: "variable", label: "公共变量" },
  { value: "external_api", label: "外部 API" },
  { value: "external_grpc", label: "外部 gRPC" },
  { value: "external_graphql", label: "外部 GraphQL" },
  { value: "external_websocket", label: "外部 WebSocket" },
  { value: "external_webhook", label: "外部 Webhook" },
  { value: "external_message_queue", label: "外部消息队列 / 事件总线" },
  { value: "external_database", label: "外部数据库" },
  { value: "external_cache", label: "外部缓存" },
  { value: "external_object_storage", label: "外部对象存储" },
  { value: "external_file_transfer", label: "外部文件传输" },
  { value: "external_function", label: "外部函数" },
  { value: "external_sdk", label: "外部 SDK" },
  { value: "other", label: "其他" },
];

const categoryLabels = Object.fromEntries(
  categoryOptions.map((item) => [item.value, item.label]),
);

export function ProjectOverviewTabs({ projectId }: Props) {
  const { message, modal } = App.useApp();
  const queryClient = useQueryClient();
  const technologyQuery = useQuery({
    queryKey: ["technology", projectId],
    queryFn: () => api.technology(projectId),
  });
  const sharedQuery = useQuery({
    queryKey: ["capabilities", projectId],
    queryFn: () => api.capabilities(projectId),
  });
  const candidatesQuery = useQuery({
    queryKey: ["capabilityCandidates", projectId],
    queryFn: () => api.capabilityCandidates(projectId),
    refetchInterval: 5_000,
  });
  const actionCatalogQuery = useQuery({
    queryKey: ["projectActionCatalog", projectId],
    queryFn: () => api.projectActionCatalog(projectId),
    refetchInterval: 5_000,
  });
  const projectActionsQuery = useQuery({
    queryKey: ["projectActions", projectId],
    queryFn: () => api.projectActions(projectId),
    refetchInterval: 5_000,
  });
  const [summary, setSummary] = useState("");
  const [items, setItems] = useState<TechnologyItem[]>([]);
  const [sharedOpen, setSharedOpen] = useState(false);
  const [editingShared, setEditingShared] = useState<SharedCapability>();
  const [acceptingCandidateId, setAcceptingCandidateId] = useState<string>();
  const [selectedAction, setSelectedAction] =
    useState<ProjectActionCatalogItem>();
  const [actionInstruction, setActionInstruction] = useState("");
  const [licenseType, setLicenseType] = useState<string>();
  const [actionDraft, setActionDraft] = useState<ProjectActionRun>();
  const [dismissedActionDraftId, setDismissedActionDraftId] =
    useState<string>();
  const [excludedFiles, setExcludedFiles] = useState<string[]>([]);
  const [autoCommandReview, setAutoCommandReview] = useState(false);
  const [form] = Form.useForm();
  const sharedCategory = Form.useWatch("category", form);
  const isExternal = String(sharedCategory ?? "").startsWith("external_");

  useEffect(() => {
    if (!technologyQuery.data) return;
    setSummary(technologyQuery.data.content.summary);
    setItems(technologyQuery.data.content.items);
  }, [technologyQuery.data]);

  useEffect(() => {
    if (actionDraft || !projectActionsQuery.data || !actionCatalogQuery.data) {
      return;
    }
    const latestDraft = projectActionsQuery.data.find(
      (run) => run.stage === "draft",
    );
    if (!latestDraft || latestDraft.id === dismissedActionDraftId) return;
    setActionDraft(latestDraft);
    setSelectedAction(
      actionCatalogQuery.data.find(
        (item) => item.action_type === latestDraft.action_type,
      ),
    );
    setActionInstruction(latestDraft.instruction ?? "");
    setExcludedFiles(latestDraft.excluded_files ?? []);
    setAutoCommandReview(latestDraft.auto_command_review);
  }, [
    actionCatalogQuery.data,
    actionDraft,
    dismissedActionDraftId,
    projectActionsQuery.data,
  ]);

  const saveTechnology = useMutation({
    mutationFn: () => api.saveTechnology(projectId, { summary, items }),
    onSuccess: () => {
      message.success("技术路线已保存，相关设计需要重新复核");
      void queryClient.invalidateQueries({ queryKey: ["technology", projectId] });
      void queryClient.invalidateQueries({ queryKey: ["scopes", projectId] });
    },
    onError: (error) => message.error(`保存技术路线失败：${error.message}`),
  });
  const approveTechnology = useMutation({
    mutationFn: () => api.approveTechnology(projectId),
    onSuccess: () => {
      message.success("技术路线已确认");
      void queryClient.invalidateQueries({ queryKey: ["technology", projectId] });
    },
    onError: (error) => message.error(`确认技术路线失败：${error.message}`),
  });
  const saveShared = useMutation({
    mutationFn: async () => {
      const value = await form.validateFields();
      const details = value.details ?? {};
      const payload = {
        stable_key: value.stable_key || undefined,
        category: value.category,
        name: value.name,
        summary: value.summary ?? "",
        provider: value.provider ?? "",
        source: value.source ?? "manual",
        status: value.status ?? "ready",
        implementation_status: value.implementation_status ?? "planned",
        instructions: {
          signature: value.signature ?? "",
          location: details.location ?? "",
          authentication: details.authentication ?? "",
          credential_ref: details.credential_ref ?? "",
          call_instructions: details.call_instructions ?? "",
          input_example: details.input_example || undefined,
          output_schema: details.output_schema || undefined,
          extras: Object.fromEntries(
            Object.entries(details).filter(
              ([key]) =>
                ![
                  "location",
                  "authentication",
                  "credential_ref",
                  "call_instructions",
                  "input_example",
                  "output_schema",
                ].includes(key),
            ),
          ),
        },
      };
      return acceptingCandidateId
        ? api.acceptCapabilityCandidate(acceptingCandidateId, payload)
        : editingShared
        ? api.updateCapability(editingShared.id, payload)
        : api.createCapability(projectId, payload);
    },
    onSuccess: () => {
      const wasEditing = Boolean(editingShared);
      setSharedOpen(false);
      setEditingShared(undefined);
      setAcceptingCandidateId(undefined);
      form.resetFields();
      void queryClient.invalidateQueries({ queryKey: ["capabilities", projectId] });
      void queryClient.invalidateQueries({
        queryKey: ["capabilityCandidates", projectId],
      });
      message.success(wasEditing ? "共享能力已更新" : "共享能力已新增");
    },
    onError: (error) => message.error(`保存共享能力失败：${error.message}`),
  });
  const deleteShared = useMutation({
    mutationFn: api.deleteCapability,
    onSuccess: () => {
      message.success("共享能力已删除");
      void queryClient.invalidateQueries({ queryKey: ["capabilities", projectId] });
    },
    onError: (error) => message.error(`删除共享能力失败：${error.message}`),
  });
  const refreshProjectActions = () => {
    void queryClient.invalidateQueries({
      queryKey: ["projectActionCatalog", projectId],
    });
    void queryClient.invalidateQueries({
      queryKey: ["projectActions", projectId],
    });
    void queryClient.invalidateQueries({ queryKey: ["jobs", projectId] });
  };
  const previewProjectAction = useMutation({
    mutationFn: () =>
      api.previewProjectAction(projectId, {
        action_type: selectedAction!.action_type,
        instruction: actionInstruction,
        license_type: licenseType,
      }),
    onSuccess: (run) => {
      setDismissedActionDraftId(undefined);
      setActionDraft(run);
      setExcludedFiles([]);
      message.success("项目功能计划已生成，请检查后确认");
      refreshProjectActions();
    },
    onError: (error) => message.error(error.message),
  });
  const regenerateProjectAction = useMutation({
    mutationFn: () =>
      api.regenerateProjectAction(actionDraft!.id, {
        instruction: actionInstruction,
        excluded_files: excludedFiles,
      }),
    onSuccess: (run) => {
      setActionDraft(run);
      message.success("项目功能计划已重新生成");
      refreshProjectActions();
    },
    onError: (error) => message.error(error.message),
  });
  const approveProjectAction = useMutation({
    mutationFn: () =>
      api.approveProjectAction(actionDraft!.id, {
        excluded_files: excludedFiles,
        auto_command_review: autoCommandReview,
      }),
    onSuccess: () => {
      setActionDraft(undefined);
      setDismissedActionDraftId(undefined);
      setSelectedAction(undefined);
      setActionInstruction("");
      setLicenseType(undefined);
      message.success("项目功能任务已提交执行队列");
      refreshProjectActions();
    },
    onError: (error) => message.error(error.message),
  });
  const retryProjectAction = useMutation({
    mutationFn: api.retryProjectAction,
    onSuccess: () => {
      message.success("项目功能任务已重新排队");
      refreshProjectActions();
    },
    onError: (error) => message.error(error.message),
  });
  const decideProjectActionCommand = useMutation({
    mutationFn: ({
      approvalId,
      decision,
    }: {
      approvalId: string;
      decision: "approve" | "reject";
    }) =>
      decision === "approve"
        ? api.approveProjectActionCommand(approvalId)
        : api.rejectProjectActionCommand(approvalId),
    onSuccess: (_run, variables) => {
      message.success(
        variables.decision === "approve"
          ? "已批准项目命令执行一次"
          : "已拒绝项目命令",
      );
      refreshProjectActions();
    },
    onError: (error) => message.error(error.message),
  });
  const reviseProjectActionCommand = useMutation({
    mutationFn: ({
      approvalId,
      suggestion,
    }: {
      approvalId: string;
      suggestion: string;
    }) => api.reviseProjectActionCommand(approvalId, suggestion),
    onSuccess: () => {
      message.success("已按用户建议重新生成项目任务计划");
      refreshProjectActions();
    },
    onError: (error) => message.error(error.message),
  });

  const openShared = async (item?: SharedCapability) => {
    setAcceptingCandidateId(undefined);
    const detail = item ? await api.capabilityInstructions(item.id) : undefined;
    setEditingShared(detail);
    const instructions = detail?.instructions;
    form.setFieldsValue(
      detail
        ? {
            ...detail,
            signature: instructions?.signature ?? "",
            details: {
              ...emptyShared.details,
              ...(instructions?.extras ?? {}),
              location: instructions?.location ?? "",
              authentication: instructions?.authentication ?? "",
              credential_ref: instructions?.credential_ref ?? "",
              call_instructions: instructions?.call_instructions ?? "",
              input_example: instructions?.input_example ?? "",
              output_schema: instructions?.output_schema ?? "",
            },
          }
        : emptyShared,
    );
    setSharedOpen(true);
  };
  const reviewCandidate = (candidate: NonNullable<typeof candidatesQuery.data>[number]) => {
    setEditingShared(undefined);
    setAcceptingCandidateId(candidate.id);
    form.setFieldsValue({
      ...emptyShared,
      category: candidate.category,
      name: candidate.name,
      summary: candidate.summary,
      provider: candidate.provider,
      source: "extracted",
      signature: candidate.instructions.signature ?? "",
      details: {
        ...emptyShared.details,
        ...(candidate.instructions.extras ?? {}),
        location: candidate.instructions.location ?? "",
        authentication: candidate.instructions.authentication ?? "",
        credential_ref: candidate.instructions.credential_ref ?? "",
        call_instructions: candidate.instructions.call_instructions ?? "",
        input_example: candidate.instructions.input_example ?? "",
        output_schema: candidate.instructions.output_schema ?? "",
      },
    });
    setSharedOpen(true);
  };

  return (
    <>
      <Tabs
        size="small"
        items={[
          {
            key: "technology",
            label: "技术路线",
            children: (
              <div className="overview-editor">
                {technologyQuery.data?.status === "approved" ? (
                  <Alert type="success" showIcon message="技术路线已确认" />
                ) : (
                  <Alert type="warning" showIcon message="确认后才能递归细化和实现" />
                )}
                <label>路线摘要</label>
                <Input.TextArea
                  rows={3}
                  value={summary}
                  onChange={(event) => setSummary(event.target.value)}
                />
                <div className="overview-editor__heading">
                  <strong>技术条目</strong>
                  <Button
                    size="small"
                    icon={<PlusOutlined />}
                    onClick={() =>
                      setItems((current) => [
                        ...current,
                        { category: "component", name: "新条目", choice: "", purpose: "" },
                      ])
                    }
                  >
                    添加
                  </Button>
                </div>
                {items.map((item, index) => (
                  <div className="technology-item" key={`${item.category}-${index}`}>
                    <Input
                      value={item.name}
                      placeholder="条目名称"
                      onChange={(event) =>
                        setItems((current) =>
                          current.map((value, itemIndex) =>
                            itemIndex === index ? { ...value, name: event.target.value } : value,
                          ),
                        )
                      }
                    />
                    <Input
                      value={item.choice}
                      placeholder="具体选择"
                      onChange={(event) =>
                        setItems((current) =>
                          current.map((value, itemIndex) =>
                            itemIndex === index ? { ...value, choice: event.target.value } : value,
                          ),
                        )
                      }
                    />
                    <Input
                      value={item.purpose}
                      placeholder="用途"
                      onChange={(event) =>
                        setItems((current) =>
                          current.map((value, itemIndex) =>
                            itemIndex === index ? { ...value, purpose: event.target.value } : value,
                          ),
                        )
                      }
                    />
                    <Button
                      danger
                      type="text"
                      icon={<DeleteOutlined />}
                      onClick={() =>
                        setItems((current) => current.filter((_, itemIndex) => itemIndex !== index))
                      }
                    />
                  </div>
                ))}
                <Space>
                  <Button
                    icon={<SaveOutlined />}
                    loading={saveTechnology.isPending}
                    onClick={() => saveTechnology.mutate()}
                  >
                    保存修改
                  </Button>
                  <Button
                    type="primary"
                    icon={<CheckOutlined />}
                    loading={approveTechnology.isPending}
                    disabled={technologyQuery.data?.status === "approved"}
                    onClick={() => approveTechnology.mutate()}
                  >
                    确认路线
                  </Button>
                </Space>
              </div>
            ),
          },
          {
            key: "shared",
            label: `共享信息 ${sharedQuery.data?.length ?? 0}`,
            children: (
              <div className="overview-editor">
                <Button icon={<PlusOutlined />} onClick={() => void openShared()}>
                  添加共享能力
                </Button>
                <List
                  size="small"
                  dataSource={sharedQuery.data ?? []}
                  locale={{ emptyText: "确认子级设计后，接口和核心函数会汇总到这里" }}
                  renderItem={(item) => (
                    <List.Item
                      actions={[
                        <Button
                          key="edit"
                          type="text"
                          icon={<EditOutlined />}
                          onClick={() => void openShared(item)}
                        />,
                        <Button
                          key="delete"
                          type="text"
                          danger
                          icon={<DeleteOutlined />}
                          onClick={() => deleteShared.mutate(item.id)}
                        />,
                      ]}
                    >
                      <List.Item.Meta
                        title={
                          <Space size={4}>
                            <span>{item.name}</span>
                            <Tag>{categoryLabels[item.category] ?? item.category}</Tag>
                            <Tag color={item.implementation_status === "implemented" ? "green" : "default"}>
                              {item.implementation_status === "implemented" ? "已实现" : "规划中"}
                            </Tag>
                          </Space>
                        }
                        description={
                          <div className="shared-resource-description">
                            <span>
                              {item.summary || item.provider}
                            </span>
                            {item.status === "needs_review" && (
                              <small>使用说明不完整，审核完成前不会提供给模型。</small>
                            )}
                          </div>
                        }
                      />
                    </List.Item>
                  )}
                />
                {(candidatesQuery.data ?? []).some(
                  (item) => item.status === "pending",
                ) && (
                  <>
                    <Divider />
                    <strong>待审核候选</strong>
                    <List
                      size="small"
                      dataSource={(candidatesQuery.data ?? []).filter(
                        (item) => item.status === "pending",
                      )}
                      renderItem={(candidate) => (
                        <List.Item
                          actions={[
                            <Button
                              key="accept"
                              size="small"
                              type="primary"
                              onClick={() => reviewCandidate(candidate)}
                            >
                              审核并接受
                            </Button>,
                            <Button
                              key="reject"
                              size="small"
                              onClick={() =>
                                api.rejectCapabilityCandidate(candidate.id).then(() =>
                                  queryClient.invalidateQueries({
                                    queryKey: ["capabilityCandidates", projectId],
                                  }),
                                )
                              }
                            >
                              拒绝
                            </Button>,
                          ]}
                        >
                          <List.Item.Meta
                            title={candidate.name}
                            description={candidate.summary || candidate.rationale}
                          />
                        </List.Item>
                      )}
                    />
                  </>
                )}
              </div>
            ),
          },
          {
            key: "project-actions",
            label: `项目功能 ${projectActionsQuery.data?.length ?? 0}`,
            children: (
              <div className="overview-editor project-action-workbench">
                <Alert
                  type="info"
                  showIcon
                  message="项目级任务会先生成预览，确认后在隔离工作区执行"
                  description="项目级写入任务独占执行，避免与组件实现发生集成冲突。"
                />
                <div className="project-action-grid">
                  {(actionCatalogQuery.data ?? []).map((item) => (
                    <article className="project-action-card" key={item.action_type}>
                      <div>
                        {item.action_type === "readme" ||
                        item.action_type === "documentation" ? (
                          <FileTextOutlined />
                        ) : (
                          <ToolOutlined />
                        )}
                        <strong>{item.title}</strong>
                      </div>
                      <p>{item.description}</p>
                      {item.latest_run && (
                        <small>
                          最近：{item.latest_run.stage} ·{" "}
                          {new Date(item.latest_run.updated_at).toLocaleString()}
                          {item.latest_run.commit_sha
                            ? ` · ${item.latest_run.commit_sha.slice(0, 8)}`
                            : ""}
                        </small>
                      )}
                      <Button
                        size="small"
                        type="primary"
                        onClick={() => {
                          setSelectedAction(item);
                          setActionInstruction("");
                          setLicenseType(undefined);
                        }}
                      >
                        {item.button_label}
                      </Button>
                    </article>
                  ))}
                </div>
                <Divider />
                <strong>任务历史</strong>
                <List
                  size="small"
                  dataSource={projectActionsQuery.data ?? []}
                  locale={{ emptyText: "尚无项目功能任务" }}
                  renderItem={(run) => {
                    const pending = run.approvals.filter(
                      (approval) => approval.status === "pending",
                    );
                    return (
                      <List.Item
                        actions={[
                          ...(run.status === "failed" ||
                          run.status === "interrupted"
                            ? [
                                <Button
                                  key="retry"
                                  size="small"
                                  loading={
                                    retryProjectAction.isPending &&
                                    retryProjectAction.variables === run.id
                                  }
                                  onClick={() => retryProjectAction.mutate(run.id)}
                                >
                                  重试
                                </Button>,
                              ]
                            : []),
                        ]}
                      >
                        <List.Item.Meta
                          title={
                            <Space>
                              <span>{run.plan.title || run.action_type}</span>
                              <Tag>{run.stage}</Tag>
                            </Space>
                          }
                          description={
                            <div>
                              <div>{run.plan.summary}</div>
                              {run.commit_sha && (
                                <small>提交：{run.commit_sha}</small>
                              )}
                              {pending.map((approval) => (
                                <div
                                  className="project-action-approval"
                                  key={approval.id}
                                >
                                  <pre>{approval.command}</pre>
                                  <span>{approval.reason}</span>
                                  <Space>
                                    <Button
                                      size="small"
                                      type="primary"
                                      onClick={() =>
                                        decideProjectActionCommand.mutate({
                                          approvalId: approval.id,
                                          decision: "approve",
                                        })
                                      }
                                    >
                                      批准执行一次
                                    </Button>
                                    <Button
                                      size="small"
                                      danger
                                      onClick={() =>
                                        decideProjectActionCommand.mutate({
                                          approvalId: approval.id,
                                          decision: "reject",
                                        })
                                      }
                                    >
                                      拒绝
                                    </Button>
                                    <Button
                                      size="small"
                                      onClick={() => {
                                        let suggestion = "";
                                        modal.confirm({
                                          title: "用户建议修改命令",
                                          content: (
                                            <Input.TextArea
                                              rows={4}
                                              placeholder="说明希望如何修改命令或采用何种替代方案"
                                              onChange={(event) => {
                                                suggestion = event.target.value;
                                              }}
                                            />
                                          ),
                                          okText: "重新生成方案",
                                          onOk: () => {
                                            if (!suggestion.trim()) {
                                              message.warning("请填写修改意见");
                                              return Promise.reject();
                                            }
                                            return reviseProjectActionCommand.mutateAsync({
                                              approvalId: approval.id,
                                              suggestion,
                                            });
                                          },
                                        });
                                      }}
                                    >
                                      用户建议修改
                                    </Button>
                                  </Space>
                                </div>
                              ))}
                            </div>
                          }
                        />
                      </List.Item>
                    );
                  }}
                />
              </div>
            ),
          },
        ]}
      />
      <Modal
        title={selectedAction?.button_label ?? "项目功能"}
        open={Boolean(selectedAction && !actionDraft)}
        confirmLoading={previewProjectAction.isPending}
        okText="生成预览计划"
        onOk={() => previewProjectAction.mutate()}
        onCancel={() => setSelectedAction(undefined)}
      >
        <Typography.Paragraph>
          {selectedAction?.description}
        </Typography.Paragraph>
        {selectedAction?.requires_license && (
          <Select
            style={{ width: "100%", marginBottom: 12 }}
            placeholder="请选择许可证类型"
            value={licenseType}
            options={[
              { value: "MIT", label: "MIT" },
              { value: "Apache-2.0", label: "Apache 2.0" },
              { value: "GPL-3.0", label: "GPL 3.0" },
              { value: "BSD-3-Clause", label: "BSD 3-Clause" },
              { value: "Proprietary", label: "专有许可证" },
            ]}
            onChange={setLicenseType}
          />
        )}
        <Input.TextArea
          rows={5}
          value={actionInstruction}
          onChange={(event) => setActionInstruction(event.target.value)}
          placeholder={
            selectedAction?.action_type === "custom"
              ? "描述需要执行的项目级修改、约束与验收标准"
              : "可选：补充本次任务的具体要求"
          }
        />
      </Modal>
      <Modal
        width={900}
        title={actionDraft?.plan.title ?? "项目功能计划预览"}
        open={Boolean(actionDraft)}
        okText="确认并提交执行"
        confirmLoading={approveProjectAction.isPending}
        onOk={() => approveProjectAction.mutate()}
        onCancel={() => {
          setDismissedActionDraftId(actionDraft?.id);
          setActionDraft(undefined);
        }}
        footer={(_, { OkBtn, CancelBtn }) => (
          <Space wrap>
            <CancelBtn />
            <Button
              loading={regenerateProjectAction.isPending}
              onClick={() => regenerateProjectAction.mutate()}
            >
              按意见重新生成
            </Button>
            <OkBtn />
          </Space>
        )}
      >
        <Typography.Paragraph>{actionDraft?.plan.summary}</Typography.Paragraph>
        <Input.TextArea
          rows={3}
          value={actionInstruction}
          onChange={(event) => setActionInstruction(event.target.value)}
          placeholder="填写修改意见后点击重新生成"
        />
        <Checkbox
          checked={autoCommandReview}
          onChange={(event) => setAutoCommandReview(event.target.checked)}
        >
          启用命令自动审核
        </Checkbox>
        <Collapse
          items={(actionDraft?.plan.files ?? []).map((file) => ({
            key: file.path,
            label: (
              <Space>
                <Checkbox
                  checked={!excludedFiles.includes(file.path)}
                  onClick={(event) => event.stopPropagation()}
                  onChange={(event) =>
                    setExcludedFiles((current) =>
                      event.target.checked
                        ? current.filter((path) => path !== file.path)
                        : [...current, file.path],
                    )
                  }
                />
                <Tag color={file.action === "delete" ? "red" : undefined}>
                  {file.action}
                </Tag>
                <span>{file.path}</span>
              </Space>
            ),
            children: (
              <pre className="project-action-file-preview">
                {file.action === "delete" ? "该文件将被删除" : file.content}
              </pre>
            ),
          }))}
        />
        {(actionDraft?.plan.commands.length ?? 0) > 0 && (
          <>
            <Divider />
            <strong>验证命令</strong>
            <pre>{actionDraft?.plan.commands.join("\n")}</pre>
          </>
        )}
        {(actionDraft?.plan.capability_changes?.length ?? 0) > 0 && (
          <>
            <Divider />
            <strong>共享能力变更</strong>
            {(actionDraft?.plan.capability_changes ?? []).map(
              (change, index) => (
                <Typography.Paragraph
                  key={`${change.action}-${change.stable_key ?? index}`}
                >
                  <Tag>{change.action}</Tag>
                  {change.stable_key || change.capability?.name}：{change.reason}
                  {change.affected_consumers.length > 0
                    ? `（消费者：${change.affected_consumers.join("、")}）`
                    : ""}
                </Typography.Paragraph>
              ),
            )}
          </>
        )}
      </Modal>
      <Modal
        title={
          acceptingCandidateId
            ? "审核能力候选"
            : editingShared
              ? "编辑共享能力"
              : "添加共享能力"
        }
        open={sharedOpen}
        confirmLoading={saveShared.isPending}
        onOk={() => saveShared.mutate()}
        onCancel={() => {
          setSharedOpen(false);
          setEditingShared(undefined);
          setAcceptingCandidateId(undefined);
        }}
      >
        <Form form={form} layout="vertical" initialValues={emptyShared}>
          <Form.Item name="name" label="名称" rules={[{ required: true }]}>
            <Input />
          </Form.Item>
          <Form.Item name="category" label="类别">
            <Select options={categoryOptions} />
          </Form.Item>
          <Form.Item name="signature" label="签名 / 值">
            <Input />
          </Form.Item>
          <Form.Item name="provider" label="提供方">
            <Input />
          </Form.Item>
          <Form.Item name="summary" label="说明">
            <Input.TextArea rows={3} />
          </Form.Item>
          {isExternal && (
            <>
              <Alert
                type="info"
                showIcon
                message="请提供可直接执行的调用契约"
                description="凭据只填写环境变量名或密钥管理引用，不要填写密码、Token 或 API Key 明文。"
              />
              <Form.Item
                name={["details", "protocol"]}
                label={
                  sharedCategory === "external_database"
                    ? "数据库类型 / 驱动"
                    : sharedCategory === "external_grpc"
                      ? "传输协议"
                    : sharedCategory === "external_function"
                      ? "运行环境 / 调用协议"
                      : "协议 / HTTP 方法"
                }
              >
                <Input
                  placeholder={
                    sharedCategory === "external_grpc"
                      ? "例如 gRPC over HTTP/2、TLS"
                      : "例如 REST POST、PostgreSQL、Python RPC"
                  }
                />
              </Form.Item>
              <Form.Item
                name={["details", "location"]}
                label={
                  sharedCategory === "external_database"
                    ? "连接引用"
                    : sharedCategory === "external_grpc"
                      ? "gRPC 目标地址"
                    : sharedCategory === "external_function"
                      ? "函数入口"
                      : "接口地址"
                }
                rules={[{ required: true, message: "请填写明确的调用入口" }]}
              >
                <Input
                  placeholder={
                    sharedCategory === "external_database"
                      ? "例如 DATABASE_URL 或 data-source:analytics"
                      : sharedCategory === "external_grpc"
                        ? "例如 dns:///billing.example.com:443"
                      : sharedCategory === "external_function"
                        ? "例如 billing.calculate_total 或 grpc://service/Method"
                        : "例如 https://api.example.com/v1/orders"
                  }
                />
              </Form.Item>
              <Form.Item name={["details", "authentication"]} label="认证方式">
                <Input placeholder="例如 Bearer Token、OAuth2、IAM、无认证" />
              </Form.Item>
              <Form.Item name={["details", "credential_ref"]} label="凭据引用">
                <Input placeholder="例如 EXTERNAL_API_TOKEN（不要填写真实密钥）" />
              </Form.Item>
              {sharedCategory === "external_grpc" && (
                <>
                  <Form.Item
                    name={["details", "grpc_service"]}
                    label="gRPC 服务名"
                    rules={[{ required: true, message: "请填写服务名" }]}
                  >
                    <Input placeholder="例如 billing.v1.BillingService" />
                  </Form.Item>
                  <Form.Item
                    name={["details", "grpc_method"]}
                    label="gRPC 方法名"
                    rules={[{ required: true, message: "请填写方法名" }]}
                  >
                    <Input placeholder="例如 CalculateTotal" />
                  </Form.Item>
                  <Form.Item name={["details", "call_type"]} label="调用类型">
                    <Select
                      options={[
                        { value: "unary", label: "Unary" },
                        { value: "server_streaming", label: "Server streaming" },
                        { value: "client_streaming", label: "Client streaming" },
                        { value: "bidirectional_streaming", label: "Bidirectional streaming" },
                      ]}
                    />
                  </Form.Item>
                  <Form.Item
                    name={["details", "proto_contract"]}
                    label="Proto 契约 / 引用"
                    rules={[{ required: true, message: "请提供 Proto 契约或引用" }]}
                  >
                    <Input.TextArea
                      rows={5}
                      placeholder="粘贴相关 service、rpc、request、response 定义，或填写 proto 文件/注册中心引用"
                    />
                  </Form.Item>
                  <Form.Item name={["details", "metadata"]} label="Metadata 约定">
                    <Input.TextArea
                      rows={3}
                      placeholder="例如 authorization: Bearer ${GRPC_TOKEN}；x-tenant-id: tenantId"
                    />
                  </Form.Item>
                  <Form.Item name={["details", "timeout_ms"]} label="超时时间（毫秒）">
                    <Input type="number" min={1} />
                  </Form.Item>
                  <Form.Item name={["details", "retry_policy"]} label="重试策略">
                    <Input.TextArea
                      rows={3}
                      placeholder="例如仅对 UNAVAILABLE 重试 2 次，指数退避 200ms"
                    />
                  </Form.Item>
                </>
              )}
              {sharedCategory === "external_graphql" && (
                <Form.Item
                  name={["details", "graphql_operation"]}
                  label="GraphQL 操作 / 文档"
                  rules={[{ required: true, message: "请提供 Query、Mutation 或 Subscription" }]}
                >
                  <Input.TextArea
                    rows={5}
                    placeholder="填写 operationName、Query/Mutation/Subscription 文档及变量定义"
                  />
                </Form.Item>
              )}
              {sharedCategory === "external_websocket" && (
                <>
                  <Form.Item name={["details", "subscription_protocol"]} label="子协议 / 连接约定">
                    <Input placeholder="例如 graphql-transport-ws、Socket.IO、原生 WebSocket" />
                  </Form.Item>
                  <Form.Item
                    name={["details", "message_contract"]}
                    label="消息结构"
                    rules={[{ required: true, message: "请提供收发消息结构" }]}
                  >
                    <Input.TextArea
                      rows={5}
                      placeholder="描述连接握手、订阅消息、服务端推送和错误消息结构"
                    />
                  </Form.Item>
                </>
              )}
              {sharedCategory === "external_webhook" && (
                <>
                  <Form.Item
                    name={["details", "event_direction"]}
                    label="事件方向"
                    rules={[{ required: true, message: "请选择事件方向" }]}
                  >
                    <Select
                      options={[
                        { value: "incoming", label: "外部系统调用当前项目" },
                        { value: "outgoing", label: "当前项目调用外部系统" },
                      ]}
                    />
                  </Form.Item>
                  <Form.Item
                    name={["details", "message_contract"]}
                    label="事件负载结构"
                    rules={[{ required: true, message: "请提供事件负载结构" }]}
                  >
                    <Input.TextArea
                      rows={5}
                      placeholder="描述事件类型、Headers、Payload、签名校验及响应要求"
                    />
                  </Form.Item>
                </>
              )}
              {sharedCategory === "external_message_queue" && (
                <>
                  <Form.Item
                    name={["details", "destination"]}
                    label="Topic / Queue / Subject"
                    rules={[{ required: true, message: "请填写消息目标" }]}
                  >
                    <Input placeholder="例如 order.created、billing-jobs、events.>" />
                  </Form.Item>
                  <Form.Item name={["details", "consumer_group"]} label="消费者组 / Subscription">
                    <Input placeholder="例如 accounting-workers" />
                  </Form.Item>
                  <Form.Item
                    name={["details", "message_contract"]}
                    label="消息结构"
                    rules={[{ required: true, message: "请提供消息结构" }]}
                  >
                    <Input.TextArea
                      rows={5}
                      placeholder="描述消息键、Headers、Payload、版本及死信格式"
                    />
                  </Form.Item>
                  <Form.Item name={["details", "delivery_semantics"]} label="投递与确认语义">
                    <Input.TextArea
                      rows={3}
                      placeholder="例如 at-least-once、手动 ACK、幂等键、死信 Topic"
                    />
                  </Form.Item>
                </>
              )}
              {sharedCategory === "external_database" && (
                <Form.Item name={["details", "structure"]} label="数据库 / 表 / 字段结构">
                  <Input.TextArea
                    rows={4}
                    placeholder="描述 schema、表、字段、主外键及可用视图"
                  />
                </Form.Item>
              )}
              {sharedCategory === "external_cache" && (
                <>
                  <Form.Item
                    name={["details", "key_pattern"]}
                    label="Key 命名规则"
                    rules={[{ required: true, message: "请提供 Key 规则" }]}
                  >
                    <Input placeholder="例如 user:{userId}:profile" />
                  </Form.Item>
                  <Form.Item
                    name={["details", "data_contract"]}
                    label="缓存数据结构"
                    rules={[{ required: true, message: "请提供缓存数据结构" }]}
                  >
                    <Input.TextArea rows={4} placeholder="描述数据类型、字段、TTL 和一致性要求" />
                  </Form.Item>
                </>
              )}
              {sharedCategory === "external_object_storage" && (
                <>
                  <Form.Item
                    name={["details", "container"]}
                    label="Bucket / Container"
                    rules={[{ required: true, message: "请填写存储容器" }]}
                  >
                    <Input placeholder="例如 finance-reports-prod" />
                  </Form.Item>
                  <Form.Item
                    name={["details", "key_pattern"]}
                    label="对象键规则"
                    rules={[{ required: true, message: "请提供对象键规则" }]}
                  >
                    <Input placeholder="例如 reports/{tenantId}/{yyyy}/{id}.pdf" />
                  </Form.Item>
                  <Form.Item name={["details", "data_contract"]} label="对象格式与元数据">
                    <Input.TextArea rows={4} placeholder="描述 MIME、编码、Metadata 和生命周期" />
                  </Form.Item>
                </>
              )}
              {sharedCategory === "external_file_transfer" && (
                <>
                  <Form.Item
                    name={["details", "path_pattern"]}
                    label="远端路径 / 文件规则"
                    rules={[{ required: true, message: "请提供路径或文件规则" }]}
                  >
                    <Input placeholder="例如 /incoming/{yyyyMMdd}/orders-*.csv" />
                  </Form.Item>
                  <Form.Item
                    name={["details", "file_contract"]}
                    label="文件格式与结构"
                    rules={[{ required: true, message: "请提供文件契约" }]}
                  >
                    <Input.TextArea
                      rows={5}
                      placeholder="描述 CSV/JSON/XML 字段、编码、压缩、校验和及完成标记"
                    />
                  </Form.Item>
                </>
              )}
              {sharedCategory === "external_function" && (
                <Form.Item
                  name={["details", "function_runtime"]}
                  label="函数运行环境"
                  rules={[{ required: true, message: "请提供运行环境" }]}
                >
                  <Input placeholder="例如 Python 3.12 Lambda、Node.js SDK、JVM RMI" />
                </Form.Item>
              )}
              {sharedCategory === "external_sdk" && (
                <>
                  <Form.Item
                    name={["details", "package_name"]}
                    label="SDK 包名 / 版本"
                    rules={[{ required: true, message: "请提供包名" }]}
                  >
                    <Input placeholder="例如 @vendor/payments-sdk@^3.2" />
                  </Form.Item>
                  <Form.Item
                    name={["details", "initialization"]}
                    label="初始化方式"
                    rules={[{ required: true, message: "请提供初始化方式" }]}
                  >
                    <Input.TextArea
                      rows={4}
                      placeholder="描述客户端创建、配置项、凭据引用和资源释放"
                    />
                  </Form.Item>
                </>
              )}
              {[
                "external_api",
                "external_graphql",
                "external_websocket",
                "external_webhook",
              ].includes(String(sharedCategory)) && (
                <Form.Item name={["details", "metadata"]} label="Headers / Metadata 约定">
                  <Input.TextArea
                    rows={3}
                    placeholder="描述必需 Headers、Trace ID、租户信息和内容类型"
                  />
                </Form.Item>
              )}
              <Form.Item
                name={["details", "input_example"]}
                label={sharedCategory === "external_database" ? "查询示例" : "输入 / 请求示例"}
              >
                <Input.TextArea rows={4} placeholder="可填写 JSON、SQL 或函数参数示例" />
              </Form.Item>
              <Form.Item name={["details", "output_schema"]} label="返回结构">
                <Input.TextArea rows={4} placeholder="描述返回字段、类型和错误格式" />
              </Form.Item>
              <Form.Item
                name={["details", "call_instructions"]}
                label="明确调用方式"
                rules={[{ required: true, message: "请填写明确的调用步骤" }]}
              >
                <Input.TextArea
                  rows={5}
                  placeholder="按顺序说明如何建立连接、传入参数、执行调用、处理返回值和错误"
                />
              </Form.Item>
            </>
          )}
          <Form.Item name="implementation_status" label="状态">
            <Select
              options={[
                { value: "planned", label: "规划中" },
                { value: "implemented", label: "已实现" },
              ]}
            />
          </Form.Item>
        </Form>
      </Modal>
    </>
  );
}
