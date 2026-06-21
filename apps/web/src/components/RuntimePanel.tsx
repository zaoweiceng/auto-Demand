import {
  CaretRightOutlined,
  DeleteOutlined,
  EditOutlined,
  PauseOutlined,
  PlusOutlined,
  ReloadOutlined,
} from "@ant-design/icons";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { App, Button, Empty, Form, Input, Modal, Select, Space, Tabs, Tag } from "antd";
import { useMemo, useState } from "react";

import { api } from "../api";
import { jobStatusLabels } from "../localization";
import type { StartupConfig } from "../types";

interface Props {
  projectId?: string;
}

const defaults = {
  name: "",
  command: "",
  working_directory: ".",
  service_type: "service",
  sort_order: 0,
};

export function RuntimePanel({ projectId }: Props) {
  const { message } = App.useApp();
  const queryClient = useQueryClient();
  const [editorOpen, setEditorOpen] = useState(false);
  const [editing, setEditing] = useState<StartupConfig>();
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const [form] = Form.useForm();
  const configsQuery = useQuery({
    queryKey: ["startupConfigs", projectId],
    queryFn: () => api.startupConfigs(projectId!),
    enabled: Boolean(projectId),
  });
  const sessionsQuery = useQuery({
    queryKey: ["runtimeSessions", projectId],
    queryFn: () => api.runtimeSessions(projectId!),
    enabled: Boolean(projectId),
    refetchInterval: 2_000,
  });
  const invalidate = () =>
    void queryClient.invalidateQueries({ queryKey: ["runtimeSessions", projectId] });
  const startMutation = useMutation({
    mutationFn: api.startRuntime,
    onSuccess: () => {
      invalidate();
      message.success("启动命令已提交");
    },
    onError: (error) => message.error(`启动失败：${error.message}`),
  });
  const stopMutation = useMutation({
    mutationFn: api.stopRuntime,
    onSuccess: () => {
      invalidate();
      message.success("运行任务已停止");
    },
    onError: (error) => message.error(`停止失败：${error.message}`),
  });
  const restartMutation = useMutation({
    mutationFn: api.restartRuntime,
    onSuccess: () => {
      invalidate();
      message.success("运行任务已重新启动");
    },
    onError: (error) => message.error(`重启失败：${error.message}`),
  });
  const saveMutation = useMutation({
    mutationFn: async () => {
      const values = await form.validateFields();
      return editing
        ? api.updateStartupConfig(editing.id, values)
        : api.createStartupConfig(projectId!, values);
    },
    onSuccess: () => {
      const wasEditing = Boolean(editing);
      setEditorOpen(false);
      setEditing(undefined);
      form.resetFields();
      void queryClient.invalidateQueries({ queryKey: ["startupConfigs", projectId] });
      message.success(wasEditing ? "启动配置已更新" : "启动配置已创建");
    },
    onError: (error) => message.error(`保存启动配置失败：${error.message}`),
  });
  const deleteMutation = useMutation({
    mutationFn: api.deleteStartupConfig,
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ["startupConfigs", projectId] });
      message.success("启动配置已删除");
    },
    onError: (error) => message.error(`删除启动配置失败：${error.message}`),
  });
  const configById = useMemo(
    () => new Map((configsQuery.data ?? []).map((config) => [config.id, config])),
    [configsQuery.data],
  );

  if (!projectId) {
    return <Empty description="请选择项目" />;
  }

  const openEditor = (config?: StartupConfig) => {
    setEditing(config);
    form.setFieldsValue(config ?? defaults);
    setEditorOpen(true);
  };

  return (
    <div className="runtime-panel">
      <div className="runtime-panel__configs">
        <Button size="small" icon={<PlusOutlined />} onClick={() => openEditor()}>
          启动配置
        </Button>
        {(configsQuery.data ?? []).map((config) => {
          const session = (sessionsQuery.data ?? []).find(
            (item) => item.config_id === config.id && item.status === "running",
          );
          return (
            <div className="runtime-config" key={config.id}>
              <span>
                <strong>{config.name}</strong>
                <small>{config.command}</small>
              </span>
              {session ? (
                <>
                  <Button
                    size="small"
                    icon={<PauseOutlined />}
                    onClick={() => stopMutation.mutate(session.id)}
                  >
                    停止
                  </Button>
                  <Button
                    size="small"
                    icon={<ReloadOutlined />}
                    onClick={() => restartMutation.mutate(session.id)}
                  />
                </>
              ) : (
                <Button
                  size="small"
                  type="primary"
                  icon={<CaretRightOutlined />}
                  onClick={() => startMutation.mutate(config.id)}
                >
                  启动
                </Button>
              )}
              <Button size="small" type="text" icon={<EditOutlined />} onClick={() => openEditor(config)} />
              <Button
                size="small"
                type="text"
                danger
                icon={<DeleteOutlined />}
                onClick={() => deleteMutation.mutate(config.id)}
              />
            </div>
          );
        })}
      </div>
      {(sessionsQuery.data ?? []).length === 0 ? (
        <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="启动项目后在这里查看日志" />
      ) : (
        <Tabs
          className="runtime-terminals"
          size="small"
          items={(sessionsQuery.data ?? []).map((session) => {
            const config = configById.get(session.config_id);
            const isCollapsed = collapsed.has(session.id);
            return {
              key: session.id,
              label: (
                <Space size={4}>
                  {config?.name ?? "启动会话"}
                  <Tag>{jobStatusLabels[session.status]}</Tag>
                </Space>
              ),
              children: (
                <div className="runtime-terminal">
                  <div className="runtime-terminal__header">
                    <span>
                      PID {session.pid ?? "—"} · exit {session.exit_code ?? "—"}
                    </span>
                    <Button
                      size="small"
                      type="text"
                      onClick={() =>
                        setCollapsed((current) => {
                          const next = new Set(current);
                          if (next.has(session.id)) next.delete(session.id);
                          else next.add(session.id);
                          return next;
                        })
                      }
                    >
                      {isCollapsed ? "展开" : "折叠"}
                    </Button>
                  </div>
                  {!isCollapsed && <pre>{session.log_text || "等待输出…"}</pre>}
                </div>
              ),
            };
          })}
        />
      )}
      <Modal
        title={editing ? "编辑启动配置" : "新增启动配置"}
        open={editorOpen}
        confirmLoading={saveMutation.isPending}
        onOk={() => saveMutation.mutate()}
        onCancel={() => setEditorOpen(false)}
      >
        <Form form={form} layout="vertical" initialValues={defaults}>
          <Form.Item name="name" label="名称" rules={[{ required: true }]}>
            <Input />
          </Form.Item>
          <Form.Item name="command" label="启动命令" rules={[{ required: true }]}>
            <Input placeholder="例如 pnpm dev" />
          </Form.Item>
          <Form.Item name="working_directory" label="工作目录">
            <Input placeholder="." />
          </Form.Item>
          <Form.Item name="service_type" label="服务类型">
            <Select
              options={["frontend", "backend", "service", "worker", "other"].map(
                (value) => ({ value, label: value }),
              )}
            />
          </Form.Item>
          <Form.Item name="sort_order" hidden>
            <Input />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  );
}
