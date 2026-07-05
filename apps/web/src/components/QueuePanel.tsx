import {
  CheckCircleOutlined,
  CloseCircleOutlined,
  LoadingOutlined,
  PauseCircleOutlined,
} from "@ant-design/icons";
import { App, Button, Empty, InputNumber, Segmented, Space, Tag, Tooltip } from "antd";
import { useState } from "react";

import { jobStatusLabels, localizeTaskMessage } from "../localization";
import type {
  DesignExpansion,
  ImplementationTask,
  Job,
  ProjectActionRun,
} from "../types";
import {
  implementationActivityDetail,
  implementationTaskDetail,
  implementationTaskTitle,
  newestFirst,
} from "../utils/execution";

interface Props {
  tasks: ImplementationTask[];
  expansions: DesignExpansion[];
  projectActions: ProjectActionRun[];
  jobs: Job[];
  open: boolean;
  updatingRunId?: string;
  retryingRunId?: string;
  completingRunId?: string;
  cancellingJobId?: string;
  retryingPreviewBatchId?: string;
  onUpdate: (
    task: ImplementationTask,
    patch: { priority?: number; max_attempts?: number },
  ) => void;
  onRetry: (task: ImplementationTask) => void;
  onComplete: (task: ImplementationTask) => void;
  onCancel: (task: ImplementationTask) => void;
  onRetryPreview: (job: Job) => void;
  dismissingRunId?: string;
  onDismiss: (task: ImplementationTask) => void;
  retryingProjectActionId?: string;
  dismissingProjectActionId?: string;
  onRetryProjectAction: (run: ProjectActionRun) => void;
  onDismissProjectAction: (run: ProjectActionRun) => void;
  onCancelProjectAction: (run: ProjectActionRun) => void;
  dismissingExpansionId?: string;
  onDismissExpansion: (expansion: DesignExpansion) => void;
  dismissingPreviewJobId?: string;
  onDismissPreviewJob: (job: Job) => void;
}

function statusIcon(task: ImplementationTask) {
  if (task.run.status === "running") return <LoadingOutlined />;
  if (task.run.status === "failed") return <CloseCircleOutlined />;
  if (task.run.status === "completed") return <CheckCircleOutlined />;
  return <PauseCircleOutlined />;
}

export function QueuePanel({
  tasks,
  expansions,
  projectActions,
  jobs,
  open,
  updatingRunId,
  retryingRunId,
  completingRunId,
  cancellingJobId,
  retryingPreviewBatchId,
  onUpdate,
  onRetry,
  onComplete,
  onCancel,
  onRetryPreview,
  dismissingRunId,
  onDismiss,
  retryingProjectActionId,
  dismissingProjectActionId,
  onRetryProjectAction,
  onDismissProjectAction,
  onCancelProjectAction,
  dismissingExpansionId,
  onDismissExpansion,
  dismissingPreviewJobId,
  onDismissPreviewJob,
}: Props) {
  const { modal } = App.useApp();
  const [filter, setFilter] = useState<"all" | "active" | "completed">("all");
  if (!open) return null;
  const queue = tasks;
  const allEntries = newestFirst(
    [
      ...expansions.map((expansion) => ({
        kind: "expansion" as const,
        updatedAt: expansion.updated_at || expansion.created_at,
        expansion,
      })),
      ...queue.map((task) => ({
        kind: "implementation" as const,
        updatedAt: task.run.updated_at || task.run.created_at,
        task,
      })),
      ...projectActions.map((projectAction) => ({
        kind: "project_action" as const,
        updatedAt: projectAction.updated_at || projectAction.created_at,
        projectAction,
      })),
      ...jobs
        .filter((job) => job.kind === "implementation_preview")
        .map((job) => ({
          kind: "implementation_preview" as const,
          updatedAt: job.updated_at || job.created_at,
          job,
        })),
    ],
    (entry) => entry.updatedAt || new Date(0).toISOString(),
  );
  const queueEntries = allEntries.filter((entry) => {
    const status =
      entry.kind === "implementation"
        ? entry.task.run.status
        : entry.kind === "expansion"
          ? entry.expansion.status
          : entry.kind === "project_action"
            ? entry.projectAction.status
            : entry.job.status;
    const completed = ["completed", "cancelled"].includes(status);
    if (filter === "completed") return completed;
    if (filter === "active") return !completed;
    return true;
  });

  return (
    <section className="queue-panel bottom-panel">
      <div className="bottom-panel__header">
        <strong>任务队列与历史</strong>
        <Space>
          <Segmented
            size="small"
            value={filter}
            onChange={(value) => setFilter(value as typeof filter)}
            options={[
              { value: "all", label: "全部" },
              { value: "active", label: "活跃" },
              { value: "completed", label: "已完成" },
            ]}
          />
          <Tag>{queueEntries.length} 项</Tag>
        </Space>
      </div>
      {queueEntries.length === 0 ? (
        <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无任务记录" />
      ) : (
        <div className="queue-list">
          {queueEntries.map((entry) => {
            if (entry.kind === "project_action") {
              const { projectAction } = entry;
              const job = jobs.find(
                (item) =>
                  item.id === projectAction.job_id &&
                  item.kind === "project_action",
              );
              const historical = ["completed", "cancelled"].includes(
                projectAction.status,
              );
              return (
                <article
                  className={`queue-item${historical ? " is-history" : ""}`}
                  key={`project-action-${projectAction.id}`}
                >
                  <div className="queue-item__header">
                    <span
                      className={`queue-item__status queue-item__status--${projectAction.status}`}
                    >
                      {projectAction.status === "running" ? (
                        <LoadingOutlined />
                      ) : projectAction.status === "completed" ? (
                        <CheckCircleOutlined />
                      ) : projectAction.status === "failed" ? (
                        <CloseCircleOutlined />
                      ) : (
                        <PauseCircleOutlined />
                      )}
                    </span>
                    <div>
                      <Tooltip title={projectAction.plan.summary}>
                        <strong>
                          {projectAction.plan.title || "项目功能任务"}
                        </strong>
                      </Tooltip>
                      <Tooltip title={projectAction.plan.summary}>
                        <small>{job?.message || "项目级任务"}</small>
                      </Tooltip>
                    </div>
                    <Tag>{jobStatusLabels[projectAction.status]}</Tag>
                  </div>
                  <div className="queue-item__meta">
                    <span>类型：{projectAction.action_type}</span>
                    <span>
                      {projectAction.plan.files.length} 个文件 ·{" "}
                      {projectAction.plan.validation.commands.length} 条命令
                    </span>
                    <span>
                      已完成 {projectAction.repair_attempts} 次有效修复
                    </span>
                  </div>
                  <details className="queue-item__plan">
                    <summary>查看项目功能计划</summary>
                    <div>
                      {projectAction.plan.files.map((file) => (
                        <span key={file.path}>
                          {file.action} · {file.path}
                        </span>
                      ))}
                      {projectAction.commit_sha && (
                        <span>提交：{projectAction.commit_sha}</span>
                      )}
                      {projectAction.plan.capability_changes?.map(
                        (change, index) => (
                          <span
                            key={`${change.action}-${change.stable_key ?? index}`}
                          >
                            共享能力 {change.action} ·{" "}
                            {change.stable_key || change.capability?.name}
                          </span>
                        ),
                      )}
                    </div>
                  </details>
                  {(projectAction.repair_rounds?.length ?? 0) > 0 && (
                    <details className="queue-item__plan">
                      <summary>查看诊断与修复证据</summary>
                      <div>
                        {projectAction.repair_rounds.map((round) => (
                          <span key={round.id}>
                            第 {round.round_number} 次有效修复 · {round.strategy} ·{" "}
                            {round.progress ? "产生进展" : "待验证或无进展"}
                          </span>
                        ))}
                      </div>
                    </details>
                  )}
                  {projectAction.approvals
                    .filter((approval) => approval.status === "pending")
                    .map((approval) => (
                      <div className="command-approval-card" key={approval.id}>
                        <strong>等待项目命令审批</strong>
                        <pre>{approval.command}</pre>
                        <p>{approval.reason}</p>
                      </div>
                    ))}
                  {projectAction.last_failure && (
                    <div className="queue-item__error">
                      <strong>失败原因</strong>
                      <pre>
                        {String(
                          projectAction.last_failure.message ??
                            JSON.stringify(projectAction.last_failure),
                        )}
                      </pre>
                    </div>
                  )}
                  <Space wrap size={6}>
                    {(projectAction.status === "failed" ||
                      projectAction.status === "interrupted") && (
                      <Button
                        size="small"
                        loading={retryingProjectActionId === projectAction.id}
                        onClick={() => onRetryProjectAction(projectAction)}
                      >
                        重试
                      </Button>
                    )}
                    {(projectAction.status === "failed" ||
                      projectAction.status === "interrupted" ||
                      projectAction.status === "cancelled" ||
                      projectAction.status === "queued" ||
                      projectAction.status === "running") && (
                      <Button
                        size="small"
                        danger
                        loading={dismissingProjectActionId === projectAction.id}
                        onClick={() => onDismissProjectAction(projectAction)}
                      >
                        移除
                      </Button>
                    )}
                    {(projectAction.status === "queued" ||
                      projectAction.status === "running") && (
                      <Button
                        size="small"
                        danger
                        onClick={() => onCancelProjectAction(projectAction)}
                      >
                        取消
                      </Button>
                    )}
                  </Space>
                </article>
              );
            }
            if (entry.kind === "implementation_preview") {
              const { job } = entry;
              const result = job.result as { batch_id?: string; tasks?: number } | null;
              const historical = ["completed", "cancelled"].includes(job.status);
              return (
                <article
                  className={`queue-item${historical ? " is-history" : ""}`}
                  key={`implementation-preview-${job.id}`}
                >
                  <div className="queue-item__header">
                    <span
                      className={`queue-item__status queue-item__status--${job.status}`}
                    >
                      {job.status === "running" ? (
                        <LoadingOutlined />
                      ) : job.status === "completed" ? (
                        <CheckCircleOutlined />
                      ) : job.status === "failed" ? (
                        <CloseCircleOutlined />
                      ) : (
                        <PauseCircleOutlined />
                      )}
                    </span>
                    <div>
                      <strong>递归实现计划生成</strong>
                      <Tooltip title={localizeTaskMessage(job.message, job.kind)}>
                        <small>{localizeTaskMessage(job.message, job.kind)}</small>
                      </Tooltip>
                    </div>
                    <Tag>{jobStatusLabels[job.status]}</Tag>
                  </div>
                  <div className="queue-item__meta">
                    <span>进度 {job.progress}%</span>
                    {result?.tasks !== undefined && (
                      <span>生成 {result.tasks} 个层级任务</span>
                    )}
                  </div>
                  {(job.error || job.status === "interrupted") && (
                    <div className="queue-item__error">
                      <strong>{job.status === "interrupted" ? "中断原因" : "失败原因"}</strong>
                      <pre>{job.error || job.message}</pre>
                    </div>
                  )}
                  {(job.status === "failed" || job.status === "interrupted") && (
                    <div className="queue-item__actions">
                      <Button
                        size="small"
                        loading={retryingPreviewBatchId === result?.batch_id}
                        onClick={() => onRetryPreview(job)}
                      >
                        {job.status === "interrupted" ? "继续生成" : "重试生成"}
                      </Button>
                    </div>
                  )}
                  {(job.status === "failed" ||
                    job.status === "interrupted" ||
                    job.status === "cancelled" ||
                    job.status === "queued" ||
                    job.status === "running") && (
                    <Space wrap size={6}>
                      <Button
                        size="small"
                        danger
                        loading={dismissingPreviewJobId === job.id}
                        onClick={() => onDismissPreviewJob(job)}
                      >
                        移除
                      </Button>
                    </Space>
                  )}
                </article>
              );
            }
            if (entry.kind === "expansion") {
              const { expansion } = entry;
            const job = jobs.find(
              (item) =>
                item.id === expansion.job_id && item.kind === "design_expansion",
            );
            const historical = ["completed", "cancelled"].includes(expansion.status);
            return (
              <article
                className={`queue-item${historical ? " is-history" : ""}`}
                key={`expansion-${expansion.id}`}
              >
                <div className="queue-item__header">
                  <span
                    className={`queue-item__status queue-item__status--${expansion.status}`}
                  >
                    {expansion.status === "running" ? (
                      <LoadingOutlined />
                    ) : expansion.status === "completed" ? (
                      <CheckCircleOutlined />
                    ) : expansion.status === "failed" ? (
                      <CloseCircleOutlined />
                    ) : (
                      <PauseCircleOutlined />
                    )}
                  </span>
                  <div>
                    <strong>递归细化设计</strong>
                    <Tooltip
                      title={
                        job
                          ? localizeTaskMessage(job.message, job.kind)
                          : "递归细化当前设计树并生成子层级"
                      }
                    >
                      <small>
                        {job
                          ? localizeTaskMessage(job.message, job.kind)
                          : "设计细化任务"}
                      </small>
                    </Tooltip>
                  </div>
                  <Tag>{jobStatusLabels[expansion.status]}</Tag>
                </div>
                <div className="queue-item__meta">
                  <span>已处理 {expansion.processed_nodes} 个节点</span>
                  <span>生成 {expansion.generated_scopes} 个层级</span>
                  <span>
                    {expansion.auto_approve_descendants
                      ? "完成后自动确认子组件"
                      : "完成后不自动确认"}
                  </span>
                </div>
                <details className="queue-item__plan">
                  <summary>查看任务详情</summary>
                  <div>
                    <span>最大深度：{expansion.max_depth}</span>
                    <span>节点上限：{expansion.node_limit}</span>
                    <span>失败分支：{expansion.failed_branches.length}</span>
                    {job?.error && <pre>{job.error}</pre>}
                  </div>
                </details>
                {(expansion.status === "failed" ||
                  expansion.status === "interrupted" ||
                  expansion.status === "cancelled" ||
                  expansion.status === "queued" ||
                  expansion.status === "running") && (
                  <Space wrap size={6}>
                    <Button
                      size="small"
                      danger
                      loading={dismissingExpansionId === expansion.id}
                      onClick={() => onDismissExpansion(expansion)}
                    >
                      移除
                    </Button>
                  </Space>
                )}
              </article>
            );
            }
            const { task } = entry;
            const { run, job } = task;
            const failure = run.last_failure;
            const pendingApprovals = task.approvals.filter(
              (approval) => approval.status === "pending",
            );
            const waitingForUpgrade = run.stage === "waiting_project_action";
            const jobResult = (job?.result ?? {}) as Record<string, unknown>;
            const wasUpgraded =
              run.status === "completed" &&
              (jobResult.preflight === "task_upgraded" ||
                typeof jobResult.upgraded_project_action_id === "string");
            const planningSolution = run.stage === "solution_planning";
            const canConfigure =
              run.status !== "running" && !planningSolution;
            const historical =
              ["completed", "cancelled"].includes(run.status) ||
              waitingForUpgrade;
            const canRetry =
              !waitingForUpgrade &&
              !planningSolution &&
              (run.status === "failed" || run.status === "interrupted");
            const canDismiss =
              !waitingForUpgrade &&
              !planningSolution &&
              (run.status === "queued" ||
                run.status === "running" ||
                run.status === "failed" ||
                run.status === "interrupted" ||
                run.status === "cancelled");
            const canCancel =
              run.job_id && (run.status === "queued" || run.status === "running");
            const canComplete =
              !waitingForUpgrade &&
              !planningSolution &&
              ["queued", "running", "failed", "interrupted"].includes(
                run.status,
              );

            return (
              <article
                className={`queue-item${historical ? " is-history" : ""}`}
                key={run.id}
              >
                <div className="queue-item__header">
                  <span className={`queue-item__status queue-item__status--${run.status}`}>
                    {statusIcon(task)}
                  </span>
                  <div>
                    <Tooltip
                      title={
                        <div>
                          <strong>{run.summary || "组件实现任务"}</strong>
                          <div>{implementationTaskDetail(task)}</div>
                        </div>
                      }
                    >
                      <strong>{implementationTaskTitle(task, 36)}</strong>
                    </Tooltip>
                    <Tooltip title={implementationActivityDetail(task)}>
                      <small>
                        {job
                          ? localizeTaskMessage(job.message, job.kind)
                          : "等待执行"}
                      </small>
                    </Tooltip>
                  </div>
                  <Tag>
                    {run.stage === "waiting_solution"
                      ? "等待选择方案"
                      : run.stage === "solution_planning"
                        ? "生成修复计划"
                      : run.stage === "waiting_approval"
                        ? "等待批准"
                        : run.stage === "waiting_project_action"
                          ? "等待升级任务"
                        : jobStatusLabels[run.status]}
                  </Tag>
                </div>

                <div className="queue-item__meta">
                  <label>
                    优先级
                    <InputNumber
                      size="small"
                      value={run.priority}
                      disabled={!canConfigure || historical}
                      onChange={(value) =>
                        value !== null &&
                        onUpdate(task, { priority: Number(value) })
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
                      disabled={!canConfigure || historical}
                      onChange={(value) =>
                        value !== null &&
                        onUpdate(task, { max_attempts: Number(value) })
                      }
                    />
                  </label>
                  <span>已尝试 {run.attempts}/{run.max_attempts}</span>
                  <span>已完成 {run.repair_attempts} 次有效修复</span>
                  <span>
                    {run.plan.files.length} 个文件 · {run.plan.validation.commands.length} 条验证命令
                  </span>
                </div>

                <details className="queue-item__plan">
                  <summary>查看累计实现计划</summary>
                  <div>
                    <strong>文件变更</strong>
                    {run.plan.files.map((file) => (
                      <span key={file.path}>{file.action} · {file.path}</span>
                    ))}
                    <strong>验证命令</strong>
                    <pre>
                      {run.plan.validation.commands
                        .map((item) => item.command)
                        .join("\n") || "无"}
                    </pre>
                    <strong>命令审批</strong>
                    {task.approvals.length > 0 ? (
                      task.approvals.map((approval) => (
                        <div key={approval.id} className="queue-item__command-run">
                          <span>
                            {approval.status}
                            {approval.exit_code !== undefined
                              ? ` · exit ${approval.exit_code}`
                              : ""}
                          </span>
                          <pre>{approval.command}</pre>
                          {approval.execution_output && (
                            <pre>{approval.execution_output}</pre>
                          )}
                        </div>
                      ))
                    ) : (
                      <span>无待审批命令</span>
                    )}
                    <strong>执行记录</strong>
                    {task.commands.length > 0 ? (
                      task.commands.map((command) => (
                        <div key={command.id} className="queue-item__command-run">
                          <span>
                            exit {command.exit_code ?? "-"} ·{" "}
                            {new Date(command.created_at).toLocaleString()}
                          </span>
                          <pre>{command.command}</pre>
                          {command.output && <pre>{command.output}</pre>}
                        </div>
                      ))
                    ) : (
                      <span>尚未执行命令</span>
                    )}
                  </div>
                </details>

                {pendingApprovals.length > 0 && (
                  <div className="command-approval-card">
                    <strong>等待批准 {pendingApprovals.length} 条高风险命令</strong>
                    <pre>{pendingApprovals.map((item) => item.command).join("\n")}</pre>
                    <p>请在“执行”面板逐条查看原因和影响范围。</p>
                  </div>
                )}
                {run.stage === "waiting_solution" && (
                  <div className="solution-option-card">
                    <strong>需要用户选择后续修复方案</strong>
                    <p>请在“执行”面板查看模型建议或输入自定义方案。</p>
                  </div>
                )}
                {waitingForUpgrade && (
                  <div className="solution-option-card">
                    <strong>已升级为项目级或契约任务</strong>
                    <p>
                      当前组件任务不会再次执行；升级任务完成后会自动同步结果并释放依赖。
                    </p>
                  </div>
                )}
                {wasUpgraded && (
                  <div className="solution-option-card">
                    <strong>升级任务已完成</strong>
                    <p>
                      {typeof jobResult.upgraded_project_action_id === "string"
                        ? "项目级或契约任务已执行完毕，原组件任务已满足。请检查设计树状态确认是否需要增量实现。"
                        : "升级任务已完成，原组件任务已满足。"}
                    </p>
                  </div>
                )}
                {planningSolution && (
                  <div className="solution-option-card">
                    <strong>正在后台生成修复计划</strong>
                    <p>刷新页面不会丢失进度，请在“执行”面板查看详情或取消操作。</p>
                  </div>
                )}

                {!waitingForUpgrade &&
                  !planningSolution &&
                  (run.status === "failed" || run.status === "interrupted") && (
                  <div className="queue-item__error">
                    <strong>失败原因</strong>
                    <p>
                      {job?.error ||
                        job?.message ||
                        (run.status === "interrupted"
                          ? "任务执行被中断，可从当前累计计划重试"
                          : "任务执行失败")}
                    </p>
                    {typeof failure?.failed_command === "string" && (
                      <>
                        <strong>失败命令</strong>
                        <pre>{failure.failed_command}</pre>
                      </>
                    )}
                    <strong>日志</strong>
                    <pre>
                      {typeof failure?.command_output === "string"
                        ? failure.command_output
                        : job?.error || "未记录命令输出"}
                    </pre>
                  </div>
                )}

                <Space wrap size={6}>
                  {canRetry && (
                    <Button
                      size="small"
                      loading={retryingRunId === run.id}
                      onClick={() => onRetry(task)}
                    >
                      重试
                    </Button>
                  )}
                  {canDismiss && (
                    <Button
                      size="small"
                      danger
                      loading={dismissingRunId === run.id}
                      onClick={() => onDismiss(task)}
                    >
                      移除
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
                          content: "仅适用于你已经在项目中手动完成变更和验证的情况。",
                          onOk: () => onComplete(task),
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
                      onClick={() => onCancel(task)}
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
