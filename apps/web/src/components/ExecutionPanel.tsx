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
  ActionRequest,
  ImplementationCommandApproval,
  ImplementationTask,
  Job,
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
  isActiveExecutionStatus,
} from "../utils/execution";

interface Props {
  tasks: ImplementationTask[];
  projectActions: ProjectActionRun[];
  actionRequests: ActionRequest[];
  previewJobs?: Job[];
  cancellingPreviewJobId?: string;
  onCancelPreviewJob?: (job: Job) => void;
  open: boolean;
  retryingRunId?: string;
  decidingApprovalId?: string;
  revisingApprovalId?: string;
  selectingSolutionRunId?: string;
  selectingSolutionOptionId?: string;
  updatingAutoReviewRunId?: string;
  onRetry?: (task: ImplementationTask) => void;
  onCancel?: (task: ImplementationTask) => void;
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
  onCancelProjectAction?: (run: ProjectActionRun) => void;
  onApproveProjectCommand?: (approval: ProjectActionApproval) => void;
  onRejectProjectCommand?: (approval: ProjectActionApproval) => void;
  onToggleProjectAutoReview?: (
    run: ProjectActionRun,
    enabled: boolean,
  ) => void;
  onSelectProjectSolution?: (
    run: ProjectActionRun,
    payload: { option_id?: string; custom_solution?: string },
  ) => void;
  retryingProjectActionId?: string;
  updatingProjectAutoReviewId?: string;
  selectingProjectSolutionId?: string;
  selectingProjectSolutionOptionId?: string;
  onRetryActionRequest?: (action: ActionRequest) => void;
  onCancelActionRequest?: (action: ActionRequest) => void;
  retryingActionRequestId?: string;
  cancellingActionRequestId?: string;
}

const stageLabels = {
  queued: "排队",
  preparing: "准备",
  writing: "写入",
  validating: "验证",
  repairing: "修复",
  solution_planning: "生成方案",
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
  actionRequests,
  previewJobs,
  cancellingPreviewJobId,
  onCancelPreviewJob,
  open,
  retryingRunId,
  decidingApprovalId,
  revisingApprovalId,
  selectingSolutionRunId,
  selectingSolutionOptionId,
  updatingAutoReviewRunId,
  onRetry,
  onCancel,
  onApproveCommand,
  onRejectCommand,
  onReviseCommand,
  onSelectSolution,
  onToggleAutoReview,
  onRetryProjectAction,
  onCancelProjectAction,
  onApproveProjectCommand,
  onRejectProjectCommand,
  onToggleProjectAutoReview,
  onSelectProjectSolution,
  retryingProjectActionId,
  updatingProjectAutoReviewId,
  selectingProjectSolutionId,
  selectingProjectSolutionOptionId,
  onRetryActionRequest,
  onCancelActionRequest,
  retryingActionRequestId,
  cancellingActionRequestId,
}: Props) {
  const [customSolution, setCustomSolution] = useState("");
  const [revisionApprovalId, setRevisionApprovalId] = useState<string>();
  const [commandSuggestion, setCommandSuggestion] = useState("");
  const [projectCustomSolution, setProjectCustomSolution] = useState("");
  const selectableTasks = tasks.filter(
    (item) =>
      isActiveExecutionStatus(item.run.status) &&
      item.run.stage !== "waiting_project_action",
  );
  const displayedTasks = selectableTasks;
  const defaultTask =
    selectCurrentImplementationTask(displayedTasks);
  const [selectedRunId, setSelectedRunId] = useState<string>();
  const [selectedProjectActionId, setSelectedProjectActionId] =
    useState<string>();
  const task = (
    selectImplementationTask(displayedTasks, selectedRunId) ?? defaultTask
  )!;
  const activeProjectActions = projectActions.filter(
    (item) => isActiveExecutionStatus(item.status),
  );
  const displayedProjectActions = activeProjectActions;
  const selectedProjectAction = displayedProjectActions.find(
    (item) => item.id === selectedProjectActionId,
  );
  // 递归实现计划预览任务本身在后台运行，尚未产出可执行的组件任务；
  // 在执行面板顶部展示其实时进度，让用户知道“生成实现计划”正在进行。
  const activePreviewJobs = (previewJobs ?? []).filter(
    (job) => job.status === "queued" || job.status === "running",
  );
  const previewSection =
    activePreviewJobs.length > 0 ? (
      <div className="execution-preview-jobs">
        {activePreviewJobs.map((job) => (
          <div className="solution-option-card" key={job.id}>
            <strong>正在生成递归实现计划</strong>
            <p>{localizeTaskMessage(job.message, job.kind)}</p>
            <Progress percent={job.progress} size="small" />
            <small>逐层拆解设计树并生成实现任务，完成后会自动出现在下方队列中。</small>
            {onCancelPreviewJob ? (
              <div style={{ marginTop: 8 }}>
                <Button
                  danger
                  size="small"
                  loading={cancellingPreviewJobId === job.id}
                  onClick={() => onCancelPreviewJob(job)}
                >
                  取消生成
                </Button>
              </div>
            ) : null}
          </div>
        ))}
      </div>
    ) : null;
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
        {previewSection ?? (
          <Empty
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            description="暂无执行任务"
          />
        )}
      </section>
    );
  }
  if (selectedProjectAction || (!task && displayedProjectActions[0])) {
    const action = selectedProjectAction ?? displayedProjectActions[0];
    const activeActionRequest = actionRequests.find(
      (item) =>
        item.target_type === "project_action" &&
        item.target_id === action.id,
    );
    const pending = action.approvals.filter(
      (approval) => approval.status === "pending",
    );
    return (
      <section className="execution-panel bottom-panel">
        <div className="bottom-panel__header">
          <strong>执行情况</strong>
          <Tag>
            {action.stage === "solution_planning"
              ? "正在生成修复计划"
              : jobStatusLabels[action.status]}
          </Tag>
        </div>
        {previewSection}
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
                <Tooltip
                  title={
                    <div>
                      <strong>{item.plan.title || "项目功能任务"}</strong>
                      <div>{item.plan.summary}</div>
                    </div>
                  }
                  placement="right"
                >
                  <span>{item.plan.title || "项目功能任务"}</span>
                </Tooltip>
                <Tooltip title={item.plan.summary} placement="right">
                  <small>{item.stage}</small>
                </Tooltip>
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
                <Tooltip
                  title={implementationTaskDetail(item)}
                  placement="right"
                >
                  <span>{implementationTaskTitle(item, 24)}</span>
                </Tooltip>
                <Tooltip
                  title={implementationActivityDetail(item)}
                  placement="right"
                >
                  <small>{jobStatusLabels[item.run.status]}</small>
                </Tooltip>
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
                <Tooltip
                  title={
                    <div>
                      <strong>{action.plan.title || "项目功能任务"}</strong>
                      <div>{action.plan.summary}</div>
                    </div>
                  }
                >
                  <strong>{action.plan.title || "项目功能任务"}</strong>
                </Tooltip>
                <Tooltip title={action.plan.summary}>
                  <small>{action.plan.summary}</small>
                </Tooltip>
                <label className="auto-command-review-toggle">
                  <Switch
                    size="small"
                    checked={action.auto_command_review}
                    loading={updatingProjectAutoReviewId === action.id}
                    onChange={(enabled) =>
                      onToggleProjectAutoReview?.(action, enabled)
                    }
                  />
                  命令自动审核
                </label>
              </div>
            </div>
            <Progress
              percent={
                activeActionRequest?.progress ??
                (action.status === "completed" ? 100 : 0)
              }
              size="small"
              status={action.status === "failed" ? "exception" : undefined}
            />
            <div className="execution-steps">
              {["排队", "准备", "写入", "验证", "审批", "集成", "完成"].map(
                (label) => <span className="execution-step" key={label}>{label}</span>,
              )}
            </div>
            {action.status === "queued" && onCancelProjectAction && (
              <div className="execution-actions">
                <Button
                  danger
                  size="small"
                  onClick={() => onCancelProjectAction(action)}
                >
                  取消任务
                </Button>
              </div>
            )}
            {activeActionRequest &&
              ["queued", "running"].includes(activeActionRequest.status) && (
                <div className="solution-option-card">
                  <strong>项目修复方案正在后台处理</strong>
                  <p>{activeActionRequest.message}</p>
                  <Progress
                    percent={activeActionRequest.progress}
                    size="small"
                  />
                  <small>刷新页面后仍会继续执行。</small>
                  <Button
                    danger
                    size="small"
                    loading={cancellingActionRequestId === activeActionRequest.id}
                    onClick={() => onCancelActionRequest?.(activeActionRequest)}
                  >
                    取消后台操作
                  </Button>
                </div>
              )}
            {activeActionRequest?.status === "failed" && (
              <div className="execution-error">
                <strong>项目修复方案生成失败</strong>
                <p>
                  {activeActionRequest.error?.message ||
                    activeActionRequest.message}
                </p>
                {activeActionRequest.retryable && (
                  <Button
                    type="primary"
                    loading={retryingActionRequestId === activeActionRequest.id}
                    onClick={() => onRetryActionRequest?.(activeActionRequest)}
                  >
                    重试生成方案
                  </Button>
                )}
              </div>
            )}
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
            {(action.repair_state?.diagnostic_kind ||
              action.repair_rounds?.length > 0) && (
              <div className="execution-error">
                <strong>
                  已完成 {action.repair_attempts} 次有效修复
                </strong>
                <p>
                  诊断：{action.repair_state?.diagnostic_kind || "待分类"}
                  {action.repair_state?.strategy
                    ? ` · 策略：${action.repair_state.strategy}`
                    : ""}
                </p>
                {(action.repair_state?.related_symbols?.length ?? 0) > 0 && (
                  <p>
                    相关符号：
                    {action.repair_state.related_symbols?.join("、")}
                  </p>
                )}
                {(action.repair_state?.evidence_files?.length ?? 0) > 0 && (
                  <p>
                    证据文件：
                    {action.repair_state.evidence_files?.join("、")}
                  </p>
                )}
                <small>
                  {action.repair_state?.progress === false
                    ? "本轮未改变失败签名，下一轮将扩大证据范围并更换策略。"
                    : "系统会继续验证补丁是否真正产生进展。"}
                </small>
              </div>
            )}
            {(action.plan.capability_changes?.length ?? 0) > 0 && (
              <div className="command-approval-panel">
                <strong>共享能力变更</strong>
                {action.plan.capability_changes.map((change, index) => (
                  <p key={`${change.action}-${change.stable_key ?? index}`}>
                    {change.action} ·{" "}
                    {change.stable_key || change.capability?.name}：{change.reason}
                  </p>
                ))}
              </div>
            )}
            {action.last_failure && (
              <div className="execution-error">
                <strong>失败信息</strong>
                <pre>{String(action.last_failure.message ?? JSON.stringify(action.last_failure))}</pre>
              </div>
            )}
            {action.stage === "waiting_solution" && (
              <div className="solution-choice-panel">
                <div>
                  <strong>项目任务需要选择后续修复方案</strong>
                  <p>请选择模型建议，或输入自己的项目级修复方向。</p>
                </div>
                {action.solution_options.map((option) => (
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
                      loading={
                        selectingProjectSolutionId === action.id &&
                        selectingProjectSolutionOptionId === option.id
                      }
                      disabled={
                        selectingProjectSolutionId === action.id &&
                        selectingProjectSolutionOptionId !== option.id
                      }
                      onClick={() =>
                        onSelectProjectSolution?.(action, {
                          option_id: option.id,
                        })
                      }
                    >
                      使用此方案修复
                    </Button>
                  </article>
                ))}
                <div className="solution-option-card">
                  <strong>使用我的项目方案</strong>
                  <Input.TextArea
                    rows={4}
                    value={projectCustomSolution}
                    placeholder="描述依赖、网络、接口或验证方面的替代修复方案"
                    onChange={(event) =>
                      setProjectCustomSolution(event.target.value)
                    }
                  />
                  <Button
                    type="primary"
                    loading={
                      selectingProjectSolutionId === action.id &&
                      selectingProjectSolutionOptionId === "__custom__"
                    }
                    disabled={
                      projectCustomSolution.trim().length < 3 ||
                      (selectingProjectSolutionId === action.id &&
                        selectingProjectSolutionOptionId !== "__custom__")
                    }
                    onClick={() =>
                      onSelectProjectSolution?.(action, {
                        custom_solution: projectCustomSolution.trim(),
                      })
                    }
                  >
                    按我的方案重新生成
                  </Button>
                </div>
              </div>
            )}
            {(action.status === "failed" || action.status === "interrupted") && (
              <Button
                data-testid={`retry-project-action-${action.id}`}
                type="primary"
                loading={retryingProjectActionId === action.id}
                onClick={() => onRetryProjectAction?.(action)}
              >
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
  const isCancelled = run.status === "cancelled";
  const isWaiting = run.stage === "waiting_approval";
  const isWaitingSolution = run.stage === "waiting_solution";
  const activeActionRequest = actionRequests.find(
    (item) =>
      item.target_type === "implementation" &&
      item.target_id === run.id,
  );

  return (
    <section className="execution-panel bottom-panel">
      <div className="bottom-panel__header">
        <strong>执行情况</strong>
        <Tag>
          {isWaitingSolution
            ? "等待选择方案"
            : run.stage === "solution_planning"
              ? "正在生成修复计划"
            : isWaiting
              ? "等待批准"
              : jobStatusLabels[run.status]}
        </Tag>
      </div>
      {previewSection}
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
              <Tooltip
                title={
                  <div>
                    <strong>{item.plan.title || "项目功能任务"}</strong>
                    <div>{item.plan.summary}</div>
                  </div>
                }
                placement="right"
              >
                <span>{item.plan.title || "项目功能任务"}</span>
              </Tooltip>
              <Tooltip title={item.plan.summary} placement="right">
                <small>{item.stage}</small>
              </Tooltip>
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
                <Tooltip
                  title={implementationActivityDetail(item)}
                  placement="right"
                >
                  <small>
                    {item.run.stage === "waiting_approval"
                      ? `等待审批${pending ? ` ${pending}` : ""}`
                      : item.run.stage === "waiting_solution"
                        ? "等待方案"
                        : jobStatusLabels[item.run.status]}
                  </small>
                </Tooltip>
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

      <div className="execution-command-history">
        <div className="execution-command-history__header">
          <strong>命令执行情况</strong>
          <Tag>{task.commands.length + task.approvals.length} 条记录</Tag>
        </div>
        {task.approvals.length > 0 && (
          <div className="execution-command-history__group">
            <strong>审批命令</strong>
            {task.approvals.map((approval) => (
              <article className="execution-command-record" key={approval.id}>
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
              </article>
            ))}
          </div>
        )}
        {task.commands.length > 0 ? (
          <div className="execution-command-history__group">
            <strong>已执行命令</strong>
            {task.commands.map((command) => (
              <article className="execution-command-record" key={command.id}>
                <span>
                  exit {command.exit_code ?? "-"} ·{" "}
                  {new Date(command.created_at).toLocaleString()}
                </span>
                <pre>{command.command}</pre>
                {command.output && <pre>{command.output}</pre>}
              </article>
            ))}
          </div>
        ) : (
          <small>当前任务尚未执行命令；开始实现或审批后会在这里显示结果。</small>
        )}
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
                loading={
                  selectingSolutionRunId === run.id &&
                  selectingSolutionOptionId === option.id
                }
                disabled={
                  selectingSolutionRunId === run.id &&
                  selectingSolutionOptionId !== option.id
                }
                onClick={() =>
                  onSelectSolution?.(task, { option_id: option.id })
                }
              >
                {option.action === "upgrade_project"
                  ? "升级为项目级任务"
                  : option.action === "upgrade_contract"
                    ? "升级为契约任务"
                    : option.action === "provision_environment"
                      ? "交由全局环境准备任务处理"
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
              loading={
                selectingSolutionRunId === run.id &&
                selectingSolutionOptionId === "__custom__"
              }
              disabled={
                customSolution.trim().length < 3 ||
                (selectingSolutionRunId === run.id &&
                  selectingSolutionOptionId !== "__custom__")
              }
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

      {run.stage === "solution_planning" && activeActionRequest && (
        <div className="solution-option-card">
          <strong>正在后台生成修复计划</strong>
          <p>{activeActionRequest.message}</p>
          <Progress percent={activeActionRequest.progress} size="small" />
          <small>可以关闭面板或刷新页面，任务状态不会丢失。</small>
          <Button
            danger
            size="small"
            loading={cancellingActionRequestId === activeActionRequest.id}
            onClick={() => onCancelActionRequest?.(activeActionRequest)}
          >
            取消后台操作
          </Button>
        </div>
      )}

      {activeActionRequest?.status === "failed" && (
        <div className="execution-error">
          <strong>修复方案生成失败</strong>
          <p>
            {activeActionRequest.error?.message || activeActionRequest.message}
          </p>
          {activeActionRequest.retryable && (
            <Button
              type="primary"
              loading={retryingActionRequestId === activeActionRequest.id}
              onClick={() => onRetryActionRequest?.(activeActionRequest)}
            >
              重试生成方案
            </Button>
          )}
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

      {(isFailed || isInterrupted || isCancelled) && (
        <div className="execution-error">
          <div className="execution-error__heading">
            <strong>{isInterrupted ? "中断信息" : isCancelled ? "已取消" : "失败命令"}</strong>
            {exitCode !== undefined && <Tag color="red">exit {exitCode}</Tag>}
          </div>
          <pre>
            {isCancelled
              ? "用户已取消任务"
              : failedCommand ??
                job?.error ??
                job?.message ??
                (isInterrupted ? "应用重启导致任务中断" : "未记录失败命令")}
          </pre>
          {!isCancelled && (
            <>
              <strong>错误日志</strong>
              <pre>{commandOutput || job?.error || "未记录命令输出"}</pre>
            </>
          )}
        </div>
      )}
      {!isFailed && !isInterrupted && !isCancelled && onCancel && (
        <div className="execution-actions">
          <Button
            danger
            size="small"
            onClick={() => onCancel(task)}
          >
            取消任务
          </Button>
        </div>
      )}
      {(isFailed || isInterrupted || isCancelled) && onRetry && (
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
