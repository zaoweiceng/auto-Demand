import {
  CheckCircleOutlined,
  CloseCircleOutlined,
  LoadingOutlined,
  PauseCircleOutlined,
} from "@ant-design/icons";
import { App, Button, Empty, InputNumber, Space, Tag } from "antd";

import { jobStatusLabels, localizeTaskMessage } from "../localization";
import type { ImplementationRun, Job } from "../types";

interface Props {
  queue: ImplementationRun[];
  jobs: Job[];
  open: boolean;
  updatingRunId?: string;
  retryingRunId?: string;
  completingRunId?: string;
  cancellingJobId?: string;
  onUpdate: (run: ImplementationRun, patch: { priority?: number; max_attempts?: number }) => void;
  onRetry: (run: ImplementationRun) => void;
  onComplete: (run: ImplementationRun) => void;
  onCancel: (run: ImplementationRun) => void;
}

function resultRecord(result: unknown): Record<string, unknown> | undefined {
  return result && typeof result === "object" && !Array.isArray(result)
    ? result as Record<string, unknown>
    : undefined;
}

function resultText(
  result: Record<string, unknown> | undefined,
  key: string,
): string | undefined {
  const value = result?.[key];
  return typeof value === "string" ? value : undefined;
}

function jobForRun(jobs: Job[], run: ImplementationRun): Job | undefined {
  return jobs.find((job) => {
    if (job.id === run.job_id) return true;
    return resultRecord(job.result)?.run_id === run.id;
  });
}

function statusIcon(run: ImplementationRun) {
  if (run.status === "running") return <LoadingOutlined />;
  if (run.status === "failed" || run.status === "interrupted") return <CloseCircleOutlined />;
  if (run.status === "completed") return <CheckCircleOutlined />;
  return <PauseCircleOutlined />;
}

export function QueuePanel({
  queue,
  jobs,
  open,
  updatingRunId,
  retryingRunId,
  completingRunId,
  cancellingJobId,
  onUpdate,
  onRetry,
  onComplete,
  onCancel,
}: Props) {
  const { modal } = App.useApp();
  if (!open) return null;

  return (
    <section className="queue-panel bottom-panel">
      <div className="bottom-panel__header">
        <strong>执行队列</strong>
        <Tag>{queue.length} 项</Tag>
      </div>
      {queue.length === 0 ? (
        <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无排队实现任务" />
      ) : (
        <div className="queue-list">
          {queue.map((run) => {
            const job = jobForRun(jobs, run);
            const result = resultRecord(job?.result);
            const failedCommand = resultText(result, "failed_command");
            const commandOutput = resultText(result, "command_output");
            const canConfigure = run.status !== "running";
            const canRetry = run.status === "failed" || run.status === "interrupted";
            const canCancel = run.job_id && (run.status === "queued" || run.status === "running");
            const canComplete = ["queued", "running", "failed", "interrupted"].includes(run.status);

            return (
              <article className="queue-item" key={run.id}>
                <div className="queue-item__header">
                  <span className={`queue-item__status queue-item__status--${run.status}`}>
                    {statusIcon(run)}
                  </span>
                  <div>
                    <strong>{run.summary || run.plan.summary || "组件实现任务"}</strong>
                    <small>
                      {job ? localizeTaskMessage(job.message, job.kind) : "等待执行"}
                    </small>
                  </div>
                  <Tag>{jobStatusLabels[run.status]}</Tag>
                </div>

                <div className="queue-item__meta">
                  <label>
                    优先级
                    <InputNumber
                      size="small"
                      value={run.priority}
                      disabled={!canConfigure}
                      onChange={(value) =>
                        value !== null && onUpdate(run, { priority: Number(value) })
                      }
                    />
                  </label>
                  <label>
                    重试次数
                    <InputNumber
                      size="small"
                      min={1}
                      max={5}
                      value={run.max_attempts}
                      disabled={!canConfigure}
                      onChange={(value) =>
                        value !== null && onUpdate(run, { max_attempts: Number(value) })
                      }
                    />
                  </label>
                  <span>
                    已尝试 {run.attempts}/{run.max_attempts}
                  </span>
                  <span>
                    {run.plan.files.length} 个文件 · {run.plan.commands.length} 条命令
                  </span>
                </div>

                <details className="queue-item__plan">
                  <summary>查看实现计划</summary>
                  <div>
                    <strong>文件变更</strong>
                    {run.plan.files.map((file) => (
                      <span key={file.path}>{file.action} · {file.path}</span>
                    ))}
                    <strong>验证命令</strong>
                    <pre>{run.plan.commands.join("\n") || "无"}</pre>
                  </div>
                </details>

                {(run.status === "failed" || job?.status === "failed") && (
                  <div className="queue-item__error">
                    <strong>失败原因</strong>
                    <p>{job?.error || job?.message || "任务执行失败"}</p>
                    {failedCommand && (
                      <>
                        <strong>失败命令</strong>
                        <pre>{failedCommand}</pre>
                      </>
                    )}
                    <strong>日志</strong>
                    <pre>{commandOutput || job?.error || "未记录命令输出"}</pre>
                  </div>
                )}

                <Space wrap size={6}>
                  {canRetry && (
                    <Button
                      size="small"
                      loading={retryingRunId === run.id}
                      onClick={() => onRetry(run)}
                    >
                      重试
                    </Button>
                  )}
                  {canComplete && (
                    <Button
                      size="small"
                      type="primary"
                      loading={completingRunId === run.id}
                      onClick={() =>
                        modal.confirm({
                          title: "标记该实现任务已完成？",
                          content: "适用于你已经在项目中手动完成变更和验证的情况。",
                          onOk: () => onComplete(run),
                        })
                      }
                    >
                      标记完成
                    </Button>
                  )}
                  {canCancel && (
                    <Button
                      size="small"
                      danger
                      loading={cancellingJobId === run.job_id}
                      onClick={() => onCancel(run)}
                    >
                      取消
                    </Button>
                  )}
                  {updatingRunId === run.id && <Tag>保存中</Tag>}
                </Space>
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
}
