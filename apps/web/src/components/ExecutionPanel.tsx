import {
  CheckCircleOutlined,
  CloseCircleOutlined,
  LoadingOutlined,
  PauseCircleOutlined,
} from "@ant-design/icons";
import {
  Button,
  Empty,
  Input,
  Progress,
  Space,
  Switch,
  Tag,
  Tooltip,
} from "antd";
import { useEffect, useState } from "react";

import { jobStatusLabels, localizeTaskMessage } from "../localization";
import type {
  ImplementationCommandApproval,
  ImplementationTask,
  ProjectActionApproval,
  ProjectActionRun,
} from "../types";
import {
  implementationStageIndex,
  implementationActivityDetail,
  implementationCurrentActivity,
  implementationTaskDetail,
  implementationTaskTitle,
  selectCurrentImplementationTask,
  selectImplementationTask,
  visibleImplementationStages,
} from "../utils/execution";

interface Props {
  tasks: ImplementationTask[];
  projectActions: ProjectActionRun[];
  open: boolean;
  retryingRunId?: string;
  decidingApprovalId?: string;
  revisingApprovalId?: string;
  selectingSolutionRunId?: string;
  updatingAutoReviewRunId?: string;
  onRetry?: (task: ImplementationTask) => void;
  onApproveCommand?: (approval: ImplementationCommandApproval) => void;
  onRejectCommand?: (approval: ImplementationCommandApproval) => void;
  onReviseCommand?: (
    approval: ImplementationCommandApproval,
    suggestion: string,
  ) => void;
  onSelectSolution?: (
    task: ImplementationTask,
    payload: { option_id?: string; custom_solution?: string },
  ) => void;
  onToggleAutoReview?: (
    task: ImplementationTask,
    enabled: boolean,
  ) => void;
  onRetryProjectAction?: (run: ProjectActionRun) => void;
  onApproveProjectCommand?: (approval: ProjectActionApproval) => void;
  onRejectProjectCommand?: (approval: ProjectActionApproval) => void;
}

const stageLabels = {
  queued: "排队",
  preparing: "准备",
  writing: "写入",
  validating: "验证",
  repairing: "修复",
  waiting_solution: "方案",
  waiting_approval: "审批",
  waiting_project_action: "升级任务",
  integrating: "集成",
  completed: "完成",
} as const;

function record(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? value as Record<string, unknown>
    : {};
}

export function ExecutionPanel({
  tasks,
  projectActions,
  open,
  retryingRunId,
  decidingApprovalId,
  revisingApprovalId,
  selectingSolutionRunId,
  updatingAutoReviewRunId,
  onRetry,
  onApproveCommand,
  onRejectCommand,
  onReviseCommand,
  onSelectSolution,
  onToggleAutoReview,
  onRetryProjectAction,
  onApproveProjectCommand,
  onRejectProjectCommand,
}: Props) {
  const [customSolution, setCustomSolution] = useState("");
  const [revisionApprovalId, setRevisionApprovalId] = useState<string>();
  const [commandSuggestion, setCommandSuggestion] = useState("");
  const selectableTasks = tasks.filter(
    (item) => !["completed", "cancelled"].includes(item.run.status),
  );
  const displayedTasks = selectableTasks.length ? selectableTasks : tasks;
  const defaultTask =
    selectCurrentImplementationTask(displayedTasks);
  const [selectedRunId, setSelectedRunId] = useState<string>();
  const [selectedProjectActionId, setSelectedProjectActionId] =
    useState<string>();
  const task = (
    selectImplementationTask(displayedTasks, selectedRunId) ?? defaultTask
  )!;
  const activeProjectActions = projectActions.filter(
    (item) => !["completed", "cancelled"].includes(item.status),
  );
  const displayedProjectActions = activeProjectActions.length
    ? activeProjectActions
    : projectActions;
  const selectedProjectAction = displayedProjectActions.find(
    (item) => item.id === selectedProjectActionId,
  );
  useEffect(() => {
    if (!task) {
      setSelectedRunId(undefined);
      return;
    }
    if (selectedRunId !== task.run.id) {
      setSelectedRunId(task.run.id);
    }
  }, [selectedRunId, task]);
  if (!open) return null;
  if (!task && displayedProjectActions.length === 0) {
    return (
      <section className="execution-panel bottom-panel">
        <div className="bottom-panel__header"><strong>执行情况</strong></div>
        <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无执行任务" />
      </section>
    );
  }
  if (selectedProjectAction || (!task && displayedProjectActions[0])) {
    const action = selectedProjectAction ?? displayedProjectActions[0];
    const pending = action.approvals.filter(
      (approval) => approval.status === "pending",
    );
    return (
      <section className="execution-panel bottom-panel">
        <div className="bottom-panel__header">
          <strong>执行情况</strong>
          <Tag>{jobStatusLabels[action.status]}</Tag>
        </div>
        <div className="execution-workspace">
          <aside className="execution-task-sidebar">
            <strong>当前任务</strong>
            {displayedProjectActions.map((item) => (
              <button
                type="button"
                key={item.id}
                className={
                  item.id === action.id
                    ? "execution-task-item is-active"
                    : "execution-task-item"
                }
                onClick={() => {
                  setSelectedProjectActionId(item.id);
                  setSelectedRunId(undefined);
                }}
              >
                <span>{item.plan.title || "项目功能任务"}</span>
                <small>{item.stage}</small>
              </button>
            ))}
            {displayedTasks.map((item) => (
              <button
                type="button"
                key={item.run.id}
                className="execution-task-item"
                onClick={() => {
                  setSelectedProjectActionId(undefined);
                  setSelectedRunId(item.run.id);
                }}
              >
                <span>{implementationTaskTitle(item, 24)}</span>
                <small>{jobStatusLabels[item.run.status]}</small>
              </button>
            ))}
          </aside>
          <div className="execution-task-detail">
            <div className="execution-summary">
              <span className="execution-summary__icon">
                {action.status === "completed" ? (
                  <CheckCircleOutlined />
                ) : action.status === "failed" ? (
                  <CloseCircleOutlined />
                ) : action.status === "running" ? (
                  <LoadingOutlined />
                ) : (
                  <PauseCircleOutlined />
                )}
              </span>
              <div>
                <strong>{action.plan.title || "项目功能任务"}</strong>
                <small>{action.plan.summary}</small>
              </div>
            </div>
            <Progress
              percent={action.status === "completed" ? 100 : 0}
              size="small"
              status={action.status === "failed" ? "exception" : undefined}
            />
            <div className="execution-steps">
              {["排队", "准备", "写入", "验证", "审批", "集成", "完成"].map(
                (label) => <span className="execution-step" key={label}>{label}</span>,
              )}
            </div>
            {pending.map((approval) => (
              <div className="command-approval-panel" key={approval.id}>
                <strong>等待批准的项目命令</strong>
                <pre>{approval.command}</pre>
                <p>{approval.reason}</p>
                <p>{approval.impact}</p>
                <Space>
                  <Button
                    type="primary"
                    onClick={() => onApproveProjectCommand?.(approval)}
                  >
                    批准执行一次
                  </Button>
                  <Button
                    danger
                    onClick={() => onRejectProjectCommand?.(approval)}
                  >
                    拒绝
                  </Button>
                </Space>
              </div>
            ))}
            {action.last_failure && (
              <div className="execution-error">
                <strong>失败信息</strong>
                <pre>{String(action.last_failure.message ?? JSON.stringify(action.last_failure))}</pre>
              </div>
            )}
            {(action.status === "failed" || action.status === "interrupted") && (
              <Button onClick={() => onRetryProjectAction?.(action)}>
                重试项目任务
              </Button>
            )}
          </div>
        </div>
      </section>
    );
  }

  const { run, job } = task!;
  const failure = run.last_failure ?? record(job?.result);
  const failedCommand =
    typeof failure.failed_command === "string" ? failure.failed_command : undefined;
  const commandOutput =
    typeof failure.command_output === "string"
      ? failure.command_output
      : typeof failure.output === "string"
        ? failure.output
        : undefined;
  const exitCode =
    typeof failure.exit_code === "number" ? failure.exit_code : undefined;
  const pendingApprovals = task.approvals.filter(
    (approval) => approval.status === "pending",
  );
  const stages = visibleImplementationStages(task);
  const stageIndex = implementationStageIndex(task, stages);
  const isFailed = run.status === "failed";
  const isInterrupted = run.status === "interrupted";
  const isWaiting = run.stage === "waiting_approval";
  const isWaitingSolution = run.stage === "waiting_solution";

  return (
    <section className="execution-panel bottom-panel">
      <div className="bottom-panel__header">
        <strong>执行情况</strong>
        <Tag>
          {isWaitingSolution
            ? "等待选择方案"
            : isWaiting
              ? "等待批准"
              : jobStatusLabels[run.status]}
        </Tag>
      </div>
      <div className="execution-workspace">
        <aside className="execution-task-sidebar">
          <strong>当前任务</strong>
          {displayedProjectActions.map((item) => (
            <button
              type="button"
              key={item.id}
              className="execution-task-item"
              onClick={() => {
                setSelectedProjectActionId(item.id);
                setSelectedRunId(undefined);
              }}
            >
              <span>{item.plan.title || "项目功能任务"}</span>
              <small>{item.stage}</small>
            </button>
          ))}
          {displayedTasks.map((item) => {
            const pending = item.approvals.filter(
              (approval) => approval.status === "pending",
            ).length;
            return (
              <button
                type="button"
                key={item.run.id}
                className={
                  item.run.id === task.run.id
                    ? "execution-task-item is-active"
                    : "execution-task-item"
                }
                onClick={() => {
                  setSelectedRunId(item.run.id);
                  setRevisionApprovalId(undefined);
                  setCommandSuggestion("");
                  setCustomSolution("");
                }}
              >
                <Tooltip
                  title={
                    <div>
                      <strong>{item.run.summary || "组件实现任务"}</strong>
                      <div>{implementationTaskDetail(item)}</div>
                    </div>
                  }
                  placement="right"
                >
                  <span>{implementationTaskTitle(item, 24)}</span>
                </Tooltip>
                <small>
                  {item.run.stage === "waiting_approval"
                    ? `等待审批${pending ? ` ${pending}` : ""}`
                    : item.run.stage === "waiting_solution"
                      ? "等待方案"
                      : item.run.stage === "waiting_project_action"
                        ? "等待升级任务"
                      : jobStatusLabels[item.run.status]}
                </small>
              </button>
            );
          })}
        </aside>
        <div className="execution-task-detail">
      <div className="execution-summary">
        <span className="execution-summary__icon">
          {run.status === "completed" ? (
            <CheckCircleOutlined />
          ) : isFailed ? (
            <CloseCircleOutlined />
          ) : isInterrupted || isWaiting || isWaitingSolution ? (
            <PauseCircleOutlined />
          ) : (
            <LoadingOutlined />
          )}
        </span>
        <div>
          <strong>
            {job
              ? localizeTaskMessage(job.message, job.kind)
              : run.summary || "组件实现任务"}
          </strong>
          {job?.error && (
            <small className="execution-summary__error">{job.error}</small>
          )}
          <Tooltip
            title={
              <div className="execution-activity-tooltip">
                {implementationActivityDetail(task)
                  .split("\n")
                  .map((line) => <div key={line}>{line}</div>)}
              </div>
            }
          >
            <small className="execution-summary__activity">
              {implementationCurrentActivity(task)}
            </small>
          </Tooltip>
          <label className="auto-command-review-toggle">
            <Switch
              size="small"
              checked={run.auto_command_review}
              loading={updatingAutoReviewRunId === run.id}
              onChange={(enabled) => onToggleAutoReview?.(task, enabled)}
            />
            命令自动审核
          </label>
        </div>
      </div>
      <Progress
        percent={job?.progress ?? (run.status === "completed" ? 100 : 0)}
        size="small"
        status={isFailed ? "exception" : undefined}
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
            {stageLabels[stage]}
          </span>
        ))}
      </div>

      {isWaitingSolution && (
        <div className="solution-choice-panel">
          <div>
            <strong>
              {run.last_failure?.exception_type === "TaskBoundaryViolation"
                ? "当前修复需要调整任务边界"
                : "自动安全修复已达到上限"}
            </strong>
            <p>
              {run.last_failure?.exception_type === "TaskBoundaryViolation"
                ? "可在当前边界内重试，或升级为项目级/契约任务。"
                : "请选择一个模型建议，或输入你自己的修复方向。"}
            </p>
          </div>
          {run.solution_options.map((option) => (
            <article className="solution-option-card" key={option.id}>
              <strong>{option.title}</strong>
              <p>{option.description}</p>
              <small>可行性：{option.rationale}</small>
              {option.tradeoffs.length > 0 && (
                <ul>
                  {option.tradeoffs.map((tradeoff) => (
                    <li key={tradeoff}>{tradeoff}</li>
                  ))}
                </ul>
              )}
              <Button
                type="primary"
                loading={selectingSolutionRunId === run.id}
                onClick={() =>
                  onSelectSolution?.(task, { option_id: option.id })
                }
              >
                {option.action === "upgrade_project"
                  ? "升级为项目级任务"
                  : option.action === "upgrade_contract"
                    ? "升级为契约任务"
                    : option.action === "retry_scoped"
                      ? "按当前边界重试"
                      : "使用此方案修复"}
              </Button>
            </article>
          ))}
          <div className="solution-option-card">
            <strong>
              {run.last_failure?.exception_type === "TaskBoundaryViolation"
                ? "采用我的跨模块方案"
                : "使用我的方案"}
            </strong>
            <Input.TextArea
              rows={4}
              value={customSolution}
              placeholder="描述你希望采用的修复方向、约束或具体做法"
              onChange={(event) => setCustomSolution(event.target.value)}
            />
            <Button
              type="primary"
              disabled={customSolution.trim().length < 3}
              loading={selectingSolutionRunId === run.id}
              onClick={() =>
                onSelectSolution?.(task, {
                  custom_solution: customSolution.trim(),
                })
              }
            >
              按我的方案生成修复计划
            </Button>
          </div>
        </div>
      )}

      {pendingApprovals.map((approval) => (
        <div className="command-approval-card" key={approval.id}>
          <div className="execution-error__heading">
            <strong>需要批准高风险命令</strong>
            <Tag color="orange">仅执行一次</Tag>
          </div>
          <pre>{approval.command}</pre>
          <strong>执行原因</strong>
          <p>{approval.reason}</p>
          <strong>影响范围</strong>
          <p>{approval.impact || "可能修改项目依赖或宿主开发环境"}</p>
          {approval.auto_review && (
            <div className="command-auto-review-result">
              <strong>自动审核结果</strong>
              <p>{approval.auto_review.reason}</p>
              <Tag>
                {approval.auto_review.decision === "auto_approve"
                  ? "已自动批准"
                  : "转人工审核"}
              </Tag>
            </div>
          )}
          <Space wrap>
            <Button
              type="primary"
              loading={decidingApprovalId === approval.id}
              onClick={() => onApproveCommand?.(approval)}
            >
              批准执行一次
            </Button>
            <Button
              danger
              loading={decidingApprovalId === approval.id}
              onClick={() => onRejectCommand?.(approval)}
            >
              拒绝并寻找替代方案
            </Button>
            <Button
              loading={revisingApprovalId === approval.id}
              onClick={() => {
                setRevisionApprovalId(
                  revisionApprovalId === approval.id ? undefined : approval.id,
                );
                setCommandSuggestion("");
              }}
            >
              用户建议修改
            </Button>
          </Space>
          {revisionApprovalId === approval.id && (
            <div className="command-revision-form">
              <Input.TextArea
                rows={3}
                value={commandSuggestion}
                placeholder="说明希望如何修改命令，例如使用已有 SDK、避免联网安装、改为项目内工具等"
                onChange={(event) => setCommandSuggestion(event.target.value)}
              />
              <Button
                type="primary"
                disabled={commandSuggestion.trim().length < 3}
                loading={revisingApprovalId === approval.id}
                onClick={() =>
                  onReviseCommand?.(approval, commandSuggestion.trim())
                }
              >
                生成新的命令
              </Button>
            </div>
          )}
        </div>
      ))}

      {(isFailed || isInterrupted) && (
        <div className="execution-error">
          <div className="execution-error__heading">
            <strong>{isInterrupted ? "中断信息" : "失败命令"}</strong>
            {exitCode !== undefined && <Tag color="red">exit {exitCode}</Tag>}
          </div>
          <pre>
            {failedCommand ??
              job?.error ??
              job?.message ??
              (isInterrupted ? "应用重启导致任务中断" : "未记录失败命令")}
          </pre>
          <strong>错误日志</strong>
          <pre>{commandOutput || job?.error || "未记录命令输出"}</pre>
        </div>
      )}
      {(isFailed || isInterrupted) && onRetry && (
        <div className="execution-actions">
          <Button
            size="small"
            loading={retryingRunId === run.id}
            onClick={() => onRetry(task)}
          >
            重试当前累计计划
          </Button>
        </div>
      )}
        </div>
      </div>
    </section>
  );
}
