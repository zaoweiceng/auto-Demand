import { CheckCircleOutlined, CloseCircleOutlined, LoadingOutlined } from "@ant-design/icons";
import { Progress, Tag } from "antd";

import { jobStatusLabels, localizeTaskMessage } from "../localization";
import type { Job } from "../types";

interface Props {
  jobs: Job[];
  open: boolean;
}

export function TaskLog({ jobs, open }: Props) {
  if (!open) return null;
  return (
    <section className="task-log bottom-panel">
      <div className="bottom-panel__header">
        <strong>任务日志</strong>
        <Tag>{jobs.length}</Tag>
      </div>
      {jobs.length === 0 ? (
        <div className="task-log__empty">任务日志会显示在这里</div>
      ) : (
        jobs.map((job) => (
          <article key={job.id} className="task-row">
            <span className="task-row__icon">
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
            <Progress
              percent={job.progress}
              size="small"
              status={job.status === "failed" ? "exception" : undefined}
              showInfo={false}
            />
            <Tag>{jobStatusLabels[job.status]}</Tag>
          </article>
        ))
      )}
    </section>
  );
}
