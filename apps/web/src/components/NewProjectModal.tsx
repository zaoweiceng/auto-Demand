import { useMutation, useQueryClient } from "@tanstack/react-query";
import { MinusCircleOutlined, PlusOutlined, UploadOutlined } from "@ant-design/icons";
import { Alert, App, Button, Checkbox, Collapse, Form, Input, Modal, Radio, Select, Space, Upload } from "antd";
import { useEffect, useState } from "react";

import { api } from "../api";
import { recordOperation } from "../operationLog";
import { useWorkspaceStore } from "../store";
import type { ProjectDesignExport } from "../types";

interface Values {
  name: string;
  goal: string;
  description: string;
  path?: string;
  kind: "new" | "existing";
  share_repository_context?: boolean;
  design_import?: ProjectDesignExport;
  capabilities?: Array<{
    category: "external_api" | "external_grpc" | "external_graphql" | "external_message_queue" | "external_database" | "external_sdk";
    name: string;
    summary?: string;
    instructions: {
      location: string;
      call_instructions: string;
      authentication?: string;
      credential_ref?: string;
    };
  }>;
}

interface Props {
  open: boolean;
  defaultRoot?: string;
  onClose: () => void;
}

export function NewProjectModal({ open, defaultRoot, onClose }: Props) {
  const [form] = Form.useForm<Values>();
  const [designImport, setDesignImport] = useState<ProjectDesignExport>();
  const { message } = App.useApp();
  const queryClient = useQueryClient();
  const setProject = useWorkspaceStore((state) => state.setProject);
  const kind = Form.useWatch("kind", form);
  const mutation = useMutation({
    mutationFn: (values: Values) =>
      api.createProject({ ...values, design_import: designImport }),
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
      setDesignImport(undefined);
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
    if (open) {
      form.setFieldsValue({ kind: "new" });
      setDesignImport(undefined);
    }
  }, [form, open]);

  const importDesignSnapshot = async (file: File) => {
    try {
      const snapshot = JSON.parse(await file.text()) as ProjectDesignExport;
      if (!snapshot.project || !snapshot.design?.scopes) {
        throw new Error("缺少 project 或 design.scopes");
      }
      setDesignImport(snapshot);
      form.setFieldsValue({
        kind: "new",
        name: snapshot.project.name,
        goal: snapshot.project.goal,
        description: snapshot.project.description,
      });
      message.success("设计 JSON 已载入，创建时会导入项目设计");
    } catch (error) {
      message.error(
        `读取设计 JSON 失败：${error instanceof Error ? error.message : "格式不正确"}`,
      );
    }
  };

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
	        <Form.Item label="设计 JSON">
	          <Space wrap>
	            <Upload
	              accept="application/json,.json"
	              beforeUpload={(file) => {
	                void importDesignSnapshot(file);
	                return false;
	              }}
	              showUploadList={false}
	            >
	              <Button icon={<UploadOutlined />}>从设计 JSON 导入</Button>
	            </Upload>
	            {designImport && (
	              <span>
	                已载入：{designImport.project.name}（{designImport.design.scopes.length} 个层级）
	              </span>
	            )}
	          </Space>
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
        {kind === "new" && (
          <Form.List name="capabilities">
            {(fields, { add, remove }) => (
              <>
                <Space className="form-list-heading">
                  <strong>外部 API / 接口（可选）</strong>
                  <Button
                    size="small"
                    icon={<PlusOutlined />}
                    onClick={() =>
                      add({
                        category: "external_api",
                        instructions: {},
                      })
                    }
                  >
                    添加
                  </Button>
                </Space>
                {fields.map((field) => (
                  <div className="nested-form-card" key={field.key}>
                    <Space align="start" wrap>
                      <Form.Item
                        {...field}
                        name={[field.name, "category"]}
                        label="类型"
                        rules={[{ required: true }]}
                      >
                        <Select
                          style={{ width: 180 }}
                          options={[
                            { value: "external_api", label: "外部 API" },
                            { value: "external_grpc", label: "外部 gRPC" },
                            { value: "external_graphql", label: "GraphQL" },
                            { value: "external_message_queue", label: "消息队列" },
                            { value: "external_database", label: "数据库" },
                            { value: "external_sdk", label: "SDK" },
                          ]}
                        />
                      </Form.Item>
                      <Form.Item
                        {...field}
                        name={[field.name, "name"]}
                        label="名称"
                        rules={[{ required: true, message: "请输入能力名称" }]}
                      >
                        <Input placeholder="例如：订单查询 API" />
                      </Form.Item>
                      <Button
                        type="text"
                        danger
                        icon={<MinusCircleOutlined />}
                        onClick={() => remove(field.name)}
                      />
                    </Space>
                    <Form.Item
                      {...field}
                      name={[field.name, "summary"]}
                      label="用途"
                    >
                      <Input placeholder="该能力解决什么问题" />
                    </Form.Item>
                    <Form.Item
                      {...field}
                      name={[field.name, "instructions", "location"]}
                      label="入口地址 / 连接引用"
                      rules={[{ required: true, message: "请填写调用入口" }]}
                    >
                      <Input placeholder="https://api.example.com/v1 或 DATABASE_URL" />
                    </Form.Item>
                    <Form.Item
                      {...field}
                      name={[field.name, "instructions", "call_instructions"]}
                      label="调用方式"
                      rules={[{ required: true, message: "请填写调用方式" }]}
                    >
                      <Input.TextArea rows={2} placeholder="方法、参数、消息或初始化步骤" />
                    </Form.Item>
                    <Space wrap>
                      <Form.Item
                        {...field}
                        name={[field.name, "instructions", "authentication"]}
                        label="认证方式"
                      >
                        <Input placeholder="OAuth2 / IAM / 无认证" />
                      </Form.Item>
                      <Form.Item
                        {...field}
                        name={[field.name, "instructions", "credential_ref"]}
                        label="凭据引用"
                      >
                        <Input placeholder="环境变量名，不填写真实密钥" />
                      </Form.Item>
                    </Space>
                    <Collapse
                      ghost
                      items={[
                        {
                          key: "advanced",
                          label: "类别专属契约",
                          children: (
                            <>
                              <Form.Item {...field} name={[field.name, "instructions", "extras", "grpc_service"]} label="gRPC 服务名">
                                <Input />
                              </Form.Item>
                              <Form.Item {...field} name={[field.name, "instructions", "extras", "grpc_method"]} label="gRPC 方法名">
                                <Input />
                              </Form.Item>
                              <Form.Item {...field} name={[field.name, "instructions", "extras", "proto_contract"]} label="Proto 契约">
                                <Input.TextArea rows={2} />
                              </Form.Item>
                              <Form.Item {...field} name={[field.name, "instructions", "extras", "graphql_operation"]} label="GraphQL 操作文档">
                                <Input.TextArea rows={2} />
                              </Form.Item>
                              <Form.Item {...field} name={[field.name, "instructions", "extras", "destination"]} label="Topic / Queue / Subject">
                                <Input />
                              </Form.Item>
                              <Form.Item {...field} name={[field.name, "instructions", "extras", "package_name"]} label="SDK 包名">
                                <Input />
                              </Form.Item>
                            </>
                          ),
                        },
                      ]}
                    />
                  </div>
                ))}
              </>
            )}
          </Form.List>
        )}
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
