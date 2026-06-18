import {
  CheckCircleOutlined,
  CloseCircleOutlined,
  LoadingOutlined,
} from "@ant-design/icons";
import { Button, Empty, Progress, Tag } from "antd";

import {
  jobStatusLabels,
  localizeTaskMessage,
} from "../localization";
import type { Job } from "../types";
import {
  implementationStageIndex,
  selectCurrentImplementationJob,
} from "../utils/execution";

interface Props {
  jobs: Job[];
  open: boolean;
  confirmingJobId?: string;
  retryingJobId?: string;
  onConfirmCommand?: (job: Job) => void;
  onRetry?: (job: Job) => void;
}

const stages = ["排队", "准备", "写入", "完成"];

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

function resultNumber(
  result: Record<string, unknown> | undefined,
  key: string,
): number | undefined {
  const value = result?.[key];
  return typeof value === "number" ? value : undefined;
}

export function ExecutionPanel({
  jobs,
  open,
  confirmingJobId,
  retryingJobId,
  onConfirmCommand,
  onRetry,
}: Props) {
  if (!open) return null;
  const job = selectCurrentImplementationJob(jobs);
  const stageIndex = implementationStageIndex(job);
  const result = resultRecord(job?.result);
  const failedCommand = resultText(result, "failed_command");
  const commandOutput = resultText(result, "command_output");
  const exitCode = resultNumber(result, "exit_code");
  const failedCommandIndex = resultNumber(result, "failed_command_index");

  return (
    <section className="execution-panel bottom-panel">
      <div className="bottom-panel__header">
        <strong>执行情况</strong>
        {job && <Tag>{jobStatusLabels[job.status]}</Tag>}
      </div>
      {!job ? (
        <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无组件实现任务" />
      ) : (
        <>
          <div className="execution-summary">
            <span className="execution-summary__icon">
              {job.status === "completed" ? (
                <CheckCircleOutlined />
              ) : job.status === "failed" ? (
                <CloseCircleOutlined />
              ) : (
                <LoadingOutlined />
              )}
            </span>
            <div>
              <strong>{localizeTaskMessage(job.message, job.kind)}</strong>
              {job.error && <small>{job.error}</small>}
            </div>
          </div>
          <Progress
            percent={job.progress}
            size="small"
            status={job.status === "failed" ? "exception" : undefined}
          />
          <div className="execution-steps">
            {stages.map((stage, index) => (
              <span
                key={stage}
                className={[
                  "execution-step",
                  index < stageIndex ? "is-done" : "",
                  index === stageIndex ? "is-current" : "",
                ].join(" ")}
              >
                {stage}
              </span>
            ))}
          </div>
          {result && (
            <dl className="execution-result">
              {typeof result.branch === "string" && (
                <>
                  <dt>分支</dt>
                  <dd>{result.branch}</dd>
                </>
              )}
              {typeof result.commit_sha === "string" && (
                <>
                  <dt>提交</dt>
                  <dd>{result.commit_sha.slice(0, 12)}</dd>
                </>
              )}
            </dl>
          )}
          {job.status === "failed" && (
            <div className="execution-error">
              <div className="execution-error__heading">
                <strong>失败命令</strong>
                {exitCode !== undefined && <Tag color="red">exit {exitCode}</Tag>}
              </div>
              <pre>{failedCommand ?? job.error ?? "未记录失败命令"}</pre>
              <strong>错误日志</strong>
              <pre>{commandOutput || job.error || "未记录命令输出"}</pre>
            </div>
          )}
          {job.status === "failed" && (
            <div className="execution-actions">
              {onRetry && (
                <Button
                  size="small"
                  loading={retryingJobId === job.id}
                  onClick={() => onRetry(job)}
                >
                  重试
                </Button>
              )}
              {onConfirmCommand && failedCommand && failedCommandIndex !== undefined && (
                <Button
                  size="small"
                  loading={confirmingJobId === job.id}
                  onClick={() => onConfirmCommand(job)}
                >
                  确认该命令已执行，继续
                </Button>
              )}
              {onRetry && (
                <Button
                  size="small"
                  type="primary"
                  loading={retryingJobId === job.id}
                  onClick={() => onRetry(job)}
                >
                  我已手动处理，重新验证
                </Button>
              )}
            </div>
          )}
        </>
      )}
    </section>
  );
}
