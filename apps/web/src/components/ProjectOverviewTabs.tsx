import {
  CheckOutlined,
  DeleteOutlined,
  EditOutlined,
  PlusOutlined,
  SaveOutlined,
} from "@ant-design/icons";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Alert,
  App,
  Button,
  Form,
  Input,
  List,
  Modal,
  Select,
  Space,
  Tabs,
  Tag,
} from "antd";
import { useEffect, useState } from "react";

import { api } from "../api";
import type { SharedResource, TechnologyItem } from "../types";

interface Props {
  projectId: string;
}

const emptyShared = {
  stable_key: "",
  category: "other" as const,
  name: "",
  signature: "",
  description: "",
  provider: "",
  source: "manual",
  implementation_status: "planned" as const,
  details: {},
};

export function ProjectOverviewTabs({ projectId }: Props) {
  const { message } = App.useApp();
  const queryClient = useQueryClient();
  const technologyQuery = useQuery({
    queryKey: ["technology", projectId],
    queryFn: () => api.technology(projectId),
  });
  const sharedQuery = useQuery({
    queryKey: ["shared", projectId],
    queryFn: () => api.sharedResources(projectId),
  });
  const [summary, setSummary] = useState("");
  const [items, setItems] = useState<TechnologyItem[]>([]);
  const [sharedOpen, setSharedOpen] = useState(false);
  const [editingShared, setEditingShared] = useState<SharedResource>();
  const [form] = Form.useForm();

  useEffect(() => {
    if (!technologyQuery.data) return;
    setSummary(technologyQuery.data.content.summary);
    setItems(technologyQuery.data.content.items);
  }, [technologyQuery.data]);

  const saveTechnology = useMutation({
    mutationFn: () => api.saveTechnology(projectId, { summary, items }),
    onSuccess: () => {
      message.success("技术路线已保存，相关设计需要重新复核");
      void queryClient.invalidateQueries({ queryKey: ["technology", projectId] });
      void queryClient.invalidateQueries({ queryKey: ["scopes", projectId] });
    },
  });
  const approveTechnology = useMutation({
    mutationFn: () => api.approveTechnology(projectId),
    onSuccess: () => {
      message.success("技术路线已确认");
      void queryClient.invalidateQueries({ queryKey: ["technology", projectId] });
    },
  });
  const saveShared = useMutation({
    mutationFn: async () => {
      const value = await form.validateFields();
      const payload = {
        ...emptyShared,
        ...value,
        stable_key: value.stable_key || undefined,
      };
      return editingShared
        ? api.updateSharedResource(editingShared.id, payload)
        : api.createSharedResource(projectId, payload);
    },
    onSuccess: () => {
      setSharedOpen(false);
      setEditingShared(undefined);
      form.resetFields();
      void queryClient.invalidateQueries({ queryKey: ["shared", projectId] });
    },
  });
  const deleteShared = useMutation({
    mutationFn: api.deleteSharedResource,
    onSuccess: () =>
      void queryClient.invalidateQueries({ queryKey: ["shared", projectId] }),
  });

  const openShared = (item?: SharedResource) => {
    setEditingShared(item);
    form.setFieldsValue(item ?? emptyShared);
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
                <Button icon={<PlusOutlined />} onClick={() => openShared()}>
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
                          onClick={() => openShared(item)}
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
                            <Tag>{item.category}</Tag>
                            <Tag color={item.implementation_status === "implemented" ? "green" : "default"}>
                              {item.implementation_status === "implemented" ? "已实现" : "规划中"}
                            </Tag>
                          </Space>
                        }
                        description={item.signature || item.description || item.provider}
                      />
                    </List.Item>
                  )}
                />
              </div>
            ),
          },
        ]}
      />
      <Modal
        title={editingShared ? "编辑共享能力" : "添加共享能力"}
        open={sharedOpen}
        confirmLoading={saveShared.isPending}
        onOk={() => saveShared.mutate()}
        onCancel={() => {
          setSharedOpen(false);
          setEditingShared(undefined);
        }}
      >
        <Form form={form} layout="vertical" initialValues={emptyShared}>
          <Form.Item name="name" label="名称" rules={[{ required: true }]}>
            <Input />
          </Form.Item>
          <Form.Item name="category" label="类别">
            <Select
              options={["function", "interface", "api", "type", "variable", "other"].map(
                (value) => ({ value, label: value }),
              )}
            />
          </Form.Item>
          <Form.Item name="signature" label="签名 / 值">
            <Input />
          </Form.Item>
          <Form.Item name="provider" label="提供方">
            <Input />
          </Form.Item>
          <Form.Item name="description" label="说明">
            <Input.TextArea rows={3} />
          </Form.Item>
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
