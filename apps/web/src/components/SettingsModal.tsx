import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Alert, App, Form, Input, Modal, Switch, Tabs } from "antd";
import { useEffect } from "react";

import { api } from "../api";
import { recordOperation } from "../operationLog";
import type { AppSettings, Provider } from "../types";

interface Props {
  open: boolean;
  settings?: AppSettings;
  provider?: Provider;
  onClose: () => void;
}

export function SettingsModal({ open, settings, provider, onClose }: Props) {
  const [systemForm] = Form.useForm();
  const [providerForm] = Form.useForm();
  const { message } = App.useApp();
  const queryClient = useQueryClient();
  const systemMutation = useMutation({
    mutationFn: (values: {
      default_projects_root: string;
      command_auto_review_default: boolean;
    }) =>
      api.saveSettings(
        values.default_projects_root,
        values.command_auto_review_default,
      ),
    onSuccess: () => {
      message.success("系统配置已保存");
      recordOperation({ projectId: null, message: "系统项目目录配置已保存" });
      void queryClient.invalidateQueries({ queryKey: ["settings"] });
    },
    onError: (error) => {
      message.error(error.message);
      recordOperation({
        projectId: null,
        status: "failed",
        message: "系统项目目录配置保存失败",
        error: error.message,
      });
    },
  });
  const providerMutation = useMutation({
    mutationFn: (values: {
      name: string;
      base_url: string;
      model_name: string;
      api_key?: string;
    }) => api.saveProvider({ ...values, id: provider?.id }),
    onSuccess: () => {
      message.success("模型配置已保存");
      recordOperation({ projectId: null, message: "大模型配置已保存" });
      void queryClient.invalidateQueries({ queryKey: ["providers"] });
      providerForm.setFieldValue("api_key", "");
    },
    onError: (error) => {
      message.error(error.message);
      recordOperation({
        projectId: null,
        status: "failed",
        message: "大模型配置保存失败",
        error: error.message,
      });
    },
  });

  useEffect(() => {
    if (!open) return;
    systemForm.setFieldsValue({
      default_projects_root: settings?.default_projects_root,
      command_auto_review_default: settings?.command_auto_review_default ?? false,
    });
    providerForm.setFieldsValue({
      name: provider?.name ?? "OpenAI Compatible",
      base_url: provider?.base_url ?? "https://api.openai.com/v1",
      model_name: provider?.model_name ?? "",
      context_window_tokens: provider?.context_window_tokens ?? 128000,
      output_reserve_tokens: provider?.output_reserve_tokens ?? 8000,
      api_key: "",
    });
  }, [open, provider, providerForm, settings, systemForm]);

  return (
    <Modal
      title="系统与模型配置"
      open={open}
      footer={null}
      onCancel={onClose}
      width={640}
    >
      <Tabs
        items={[
          {
            key: "model",
            label: "大模型",
            children: (
              <Form
                form={providerForm}
                layout="vertical"
                requiredMark={false}
                onFinish={(values) => providerMutation.mutate(values)}
              >
                {!settings?.keyring_available && (
                  <Alert
                    type="warning"
                    showIcon
                    message="系统密钥环不可用，API Key 只会保留到本次服务重启。"
                    className="form-alert"
                  />
                )}
                <Form.Item name="name" label="配置名称">
                  <Input />
                </Form.Item>
                <Form.Item
                  name="base_url"
                  label="Base URL"
                  rules={[{ required: true }, { type: "url" }]}
                >
                  <Input placeholder="https://api.openai.com/v1" />
                </Form.Item>
                <Form.Item
                  name="model_name"
                  label="Model Name"
                  rules={[{ required: true, message: "请输入模型名称" }]}
                >
                  <Input placeholder="模型的实际 API 名称" />
                </Form.Item>
                <Form.Item
                  name="context_window_tokens"
                  label="上下文窗口（tokens）"
                  rules={[{ required: true }]}
                >
                  <Input type="number" min={4096} />
                </Form.Item>
                <Form.Item
                  name="output_reserve_tokens"
                  label="输出预留（tokens）"
                  rules={[{ required: true }]}
                >
                  <Input type="number" min={512} />
                </Form.Item>
                <Form.Item
                  name="api_key"
                  label={provider?.has_api_key ? "API Key（留空保持不变）" : "API Key"}
                  rules={provider?.has_api_key ? [] : [{ required: true }]}
                >
                  <Input.Password autoComplete="new-password" />
                </Form.Item>
                <button
                  className="primary-form-button"
                  type="submit"
                  disabled={providerMutation.isPending}
                >
                  保存模型配置
                </button>
              </Form>
            ),
          },
          {
            key: "system",
            label: "项目目录",
            children: (
              <Form
                form={systemForm}
                layout="vertical"
                onFinish={(values) => systemMutation.mutate(values)}
              >
                <Form.Item
                  name="default_projects_root"
                  label="默认项目根目录"
                  rules={[{ required: true }]}
                >
                  <Input />
                </Form.Item>
                <Form.Item
                  name="command_auto_review_default"
                  label="新任务默认启用命令自动审核"
                  valuePropName="checked"
                  tooltip="开启后，新创建的实现任务与项目任务默认启用命令自动审核，无需逐个手动打开开关"
                >
                  <Switch />
                </Form.Item>
                <Alert
                  type="info"
                  message={`应用数据目录：${settings?.data_dir ?? ""}`}
                  className="form-alert"
                />
                <button
                  className="primary-form-button"
                  type="submit"
                  disabled={systemMutation.isPending}
                >
                  保存目录配置
                </button>
              </Form>
            ),
          },
        ]}
      />
    </Modal>
  );
}
