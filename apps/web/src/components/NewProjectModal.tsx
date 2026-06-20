import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Alert, App, Checkbox, Form, Input, Modal, Radio } from "antd";
import { useEffect } from "react";

import { api } from "../api";
import { recordOperation } from "../operationLog";
import { useWorkspaceStore } from "../store";

interface Values {
  name: string;
  goal: string;
  description: string;
  path?: string;
  kind: "new" | "existing";
  share_repository_context?: boolean;
}

interface Props {
  open: boolean;
  defaultRoot?: string;
  onClose: () => void;
}

export function NewProjectModal({ open, defaultRoot, onClose }: Props) {
  const [form] = Form.useForm<Values>();
  const { message } = App.useApp();
  const queryClient = useQueryClient();
  const setProject = useWorkspaceStore((state) => state.setProject);
  const kind = Form.useWatch("kind", form);
  const mutation = useMutation({
    mutationFn: (values: Values) => api.createProject(values),
    onSuccess: (project) => {
      message.success(
        project.kind === "existing" ? "项目已导入，正在后台解析" : "项目已创建",
      );
      recordOperation({
        projectId: project.id,
        message: project.kind === "existing" ? "已导入项目" : "已创建项目",
        result: { project_id: project.id, name: project.name, path: project.path },
      });
      setProject(project.id);
      void queryClient.invalidateQueries({ queryKey: ["projects"] });
      form.resetFields();
      onClose();
    },
    onError: (error) => {
      message.error(error.message);
      recordOperation({
        projectId: null,
        status: "failed",
        message: "创建或导入项目失败",
        error: error.message,
      });
    },
  });

  useEffect(() => {
    if (open) form.setFieldsValue({ kind: "new" });
  }, [form, open]);

  return (
    <Modal
      title="新建或导入项目"
      open={open}
      okText={kind === "existing" ? "导入并解析" : "创建项目"}
      cancelText="取消"
      confirmLoading={mutation.isPending}
      onCancel={onClose}
      onOk={() => void form.validateFields().then((values) => mutation.mutate(values))}
      width={620}
    >
      <Form form={form} layout="vertical" requiredMark={false}>
        <Form.Item name="kind" label="项目来源">
          <Radio.Group buttonStyle="solid">
            <Radio.Button value="new">创建新项目</Radio.Button>
            <Radio.Button value="existing">导入已有目录</Radio.Button>
          </Radio.Group>
        </Form.Item>
        <Form.Item
          name="name"
          label="项目名称"
          rules={[{ required: true, message: "请输入项目名称" }]}
        >
          <Input placeholder="例如：智能客服平台" autoFocus />
        </Form.Item>
        <Form.Item
          name="goal"
          label="项目目标"
          rules={
            kind === "existing"
              ? []
              : [{ required: true, message: "请输入项目目标" }]
          }
        >
          <Input.TextArea
            rows={3}
            placeholder={
              kind === "existing"
                ? "可选；留空时将根据 README、清单和源码自动识别"
                : "描述这个项目需要解决的问题和可衡量结果"
            }
          />
        </Form.Item>
        <Form.Item name="description" label="项目介绍">
          <Input.TextArea rows={4} placeholder="补充用户、业务背景、约束等信息" />
        </Form.Item>
        <Form.Item
          name="path"
          label={kind === "existing" ? "已有项目绝对路径" : "项目目录（可选）"}
          rules={
            kind === "existing"
              ? [{ required: true, message: "导入项目必须填写目录" }]
              : []
          }
        >
          <Input
            placeholder={
              kind === "existing"
                ? "/Users/name/projects/example"
                : `默认创建在 ${defaultRoot ?? "系统项目目录"}`
            }
          />
        </Form.Item>
        {kind === "existing" && (
          <>
            <Alert
              type="info"
              showIcon
              message="导入时只扫描项目结构、清单和文档，不会修改代码。"
              className="form-alert"
            />
            <Form.Item
              name="share_repository_context"
              valuePropName="checked"
              rules={[
                {
                  validator: (_, checked) =>
                    checked
                      ? Promise.resolve()
                      : Promise.reject(
                          new Error("请确认是否允许将仓库上下文发送给模型"),
                        ),
                },
              ]}
            >
              <Checkbox>
                我确认可将过滤后的文件列表、项目清单、README 和静态源码证据
                发送到已配置的大模型服务，用于语义分层与摘要
              </Checkbox>
            </Form.Item>
          </>
        )}
      </Form>
    </Modal>
  );
}
