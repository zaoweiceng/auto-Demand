# 数据模型

## 总体说明

AutoDemand 的核心状态保存在 SQLite 中，SQLAlchemy 模型集中定义于 [apps/api/app/models.py](/Users/bytedance/project/auto-Demand/apps/api/app/models.py:1)。

从模型结构看，整个系统围绕五条主线展开：

1. 项目与需求主线
2. 设计主线
3. 实现执行主线
4. 项目级动作主线
5. 运行时与仓库分析主线

## 基础枚举

### `DesignStatus`

- `draft`
- `awaiting_approval`
- `approved`
- `stale`
- `implementing`
- `implemented`
- `failed`

用于描述设计层级的生命周期。

### `JobStatus`

- `queued`
- `running`
- `completed`
- `failed`
- `cancelled`
- `interrupted`

用于描述任务类对象的执行状态，被多个模型复用。

## 一、项目与需求相关实体

### `Project`

项目主实体，表示一个本地目录下的工作对象。

关键字段：

- `id`
- `name`
- `slug`
- `goal`
- `description`
- `path`
- `kind`：`new` 或 `existing`
- `share_repository_context`
- `git_branch`
- `scan_summary`
- `current_change_set_id`

说明：

- `scan_summary` 存储目录扫描结果，例如文件、语言分布、Git 状态。
- `current_change_set_id` 表示当前切换到的设计变更版本。

### `ProviderConfig`

模型供应商配置。

关键字段：

- `name`
- `base_url`
- `model_name`
- `secret_ref`
- `is_active`
- `last_error`
- `context_window_tokens`
- `output_reserve_tokens`

说明：

- `secret_ref` 对应 keyring 中保存的 API Key 引用，而不是明文。
- 当前实现中一次只会有一个激活 provider。

### `AppSetting`

应用级设置，采用 `key -> value(JSON)` 结构。

当前主要用途：

- 保存默认项目目录 `default_projects_root`

### `ProjectBriefRevision`

项目 brief 的版本化存档。

### `ProjectPlanRevision`

项目计划文档的版本化存档。

这两个模型说明 intake 结果不是覆盖写，而是按 revision 追加保存。

## 二、设计相关实体

### `TechnologyRoute`

技术路线版本。

关键字段：

- `project_id`
- `revision`
- `status`
- `content`

说明：

- `content` 为 JSON，包含 summary 和多个 technology item。
- 新 revision 保存后，如果旧版本已批准，会把根设计层级标记为 `stale`。

### `DesignScope`

设计树中的层级节点，是最核心的结构实体。

关键字段：

- `project_id`
- `parent_scope_id`
- `source_node_id`
- `name`
- `depth`
- `status`
- `revision`
- `viewport`
- `implementation_status`
- `implemented_revision`

说明：

- `parent_scope_id` 定义层级树结构。
- `source_node_id` 表示该 scope 来源于父层级中的哪个节点。
- `viewport` 用于保存画布视图位置。
- `implementation_status` 将设计状态和实现状态拆开管理。

### `DesignNode`

某个 `DesignScope` 内部的图节点。

关键字段：

- `scope_id`
- `node_key`
- `kind`
- `label`
- `description`
- `details`
- `position`
- `parent_node_id`
- `has_children`

说明：

- `node_key` 是层级内稳定标识。
- `kind` 可以是 system、service、component、interface、data 等。
- `parent_node_id` 支持图内部的容器层次结构。

### `DesignEdge`

某个 `DesignScope` 内部的边。

关键字段：

- `scope_id`
- `source_node_key`
- `target_node_key`
- `label`
- `kind`

### `DesignRevision`

设计快照历史。

关键字段：

- `scope_id`
- `revision`
- `reason`
- `snapshot`
- `change_set_id`

说明：

- 每次重要设计变化都可以落成快照，支持回滚。
- 可与 `ProjectChangeSet` 关联，表示该快照属于哪个设计变更集。

### `Approval`

设计审批记录。

关键字段：

- `scope_id`
- `revision`
- `note`
- `approved_at`

## 三、共享能力与契约相关实体

### `SharedCapability`

共享能力目录。

关键字段：

- `project_id`
- `stable_key`
- `category`
- `name`
- `summary`
- `provider`
- `source`
- `status`
- `implementation_status`
- `instructions`

说明：

- 通过 `(project_id, stable_key)` 约束去重。
- `instructions` 保存结构化元信息，例如签名、位置、认证方式、示例输入输出。

### `SharedCapabilityRevision`

共享能力的版本变化记录。

关键字段：

- `capability_id`
- `project_action_id`
- `action`
- `before`
- `after`
- `commit_sha`

说明：

- 主要用于追踪项目动作对能力目录的变更。

### `CapabilityCandidate`

由系统自动提取出的候选能力。

关键字段：

- `project_id`
- `action_request_id`
- `category`
- `name`
- `summary`
- `provider`
- `instructions`
- `rationale`
- `status`

说明：

- 候选状态通常为 `pending`、`accepted`、`rejected`。
- 这是“系统发现 -> 用户确认 -> 进入正式能力目录”的中间层。

### `ProjectContractRevision`

项目契约快照版本。

关键字段：

- `project_id`
- `revision`
- `source_commit_sha`
- `fingerprint`
- `snapshot`

### `InterfaceContractRevision`

接口契约文档版本。

关键字段：

- `project_id`
- `revision`
- `source_commit_sha`
- `fingerprint`
- `document`

### `DeferredInterface`

延迟接口记录，表示某个接口已被消费但尚未由正式提供方完全落地。

关键字段：

- `project_id`
- `interface_id`
- `provider_scope_id`
- `consumer_scope_id`
- `signature`
- `status`
- `stub_paths`
- `evidence_paths`
- `source_run_id`
- `resolved_at`

说明：

- 这类记录对组件级实现和最终联调非常关键。
- `uq_deferred_interface_consumer` 保证同一消费者对同一接口不会重复记录。

## 四、变更集相关实体

### `ProjectChangeSet`

设计变更版本。

关键字段：

- `project_id`
- `parent_id`
- `source`
- `instruction`
- `summary`
- `status`
- `impact_analysis`
- `design_snapshot`
- `implementation_plan`
- `implementation_plan_revision`
- `current_plan_revision_id`

说明：

- 用于表示一次设计修改的完整上下文。
- 既保存设计快照，也能关联实现计划版本。

### `ChangeSetPlanRevision`

某个 change set 下的实现计划版本。

关键字段：

- `change_set_id`
- `parent_id`
- `revision`
- `instruction`
- `plan`

说明：

- 同一设计变更集可以多次生成实现方案。
- 切换计划版本时会把旧的待审批命令标记为 `stale`。

## 五、任务与动作请求相关实体

### `Job`

统一任务展示实体，很多后台动作都会对应一条 Job。

关键字段：

- `project_id`
- `kind`
- `status`
- `progress`
- `message`
- `result`
- `error`

说明：

- 前端任务日志与进度展示主要依赖它。
- `kind` 可能是 `implementation`、`project_action`、`repository_analysis`、`design_expansion` 等。

### `ActionRequest`

用于后台恢复、修复方案生成、幂等执行等场景的动作请求。

关键字段：

- `project_id`
- `action_type`
- `target_type`
- `target_id`
- `idempotency_key`
- `payload`
- `status`
- `stage`
- `progress`
- `message`
- `result`
- `error`
- `job_id`
- `retryable`
- `recovery_policy`

说明：

- 这是“需要后台异步完成，但又不适合直接塞进实现队列或项目动作队列”的补充机制。
- 存在项目级唯一约束，用于保证幂等。

## 六、实现执行相关实体

### `ImplementationRun`

单个设计层级的实现任务。

关键字段：

- `project_id`
- `scope_id`
- `job_id`
- `status`
- `priority`
- `attempts`
- `max_attempts`
- `plan`
- `summary`
- `stage`
- `repair_attempts`
- `max_repairs`
- `cumulative_repairs`
- `last_failure`
- `solution_options`
- `selected_solution`
- `batch_id`
- `design_revision`
- `base_commit_sha`
- `plan_type`
- `auto_command_review`
- `planned_commit_sha`
- `contract_fingerprint`
- `plan_fingerprint`
- `contract_repair_attempts`

说明：

- `status` 是任务状态。
- `stage` 是更细的执行阶段，例如 `writing`、`validating`、`waiting_approval`。
- `plan` 保存文件变更和验证命令。

### `ImplementationBatch`

递归实现批次。

关键字段：

- `project_id`
- `root_scope_id`
- `status`
- `design_snapshot`
- `impact_analysis`
- `contract_fingerprint`
- `change_set_id`

说明：

- 一个批次下包含多个 `ImplementationRun`。
- 当前状态可能是 `planning`、`draft`、`queued`、`running`、`blocked`、`completed`、`failed`。

### `ImplementationDependency`

实现任务依赖边。

关键字段：

- `batch_id`
- `implementation_id`
- `depends_on_id`

说明：

- 用来驱动实现队列的依赖顺序判断。

### `CommandRun`

实现任务中的命令执行记录。

关键字段：

- `implementation_id`
- `command`
- `exit_code`
- `output`

### `ImplementationRepairRound`

实现任务的修复轮次。

关键字段：

- `implementation_id`
- `round_number`
- `diagnosis`
- `plan`
- `failure`
- `status`

### `ImplementationCommandApproval`

实现任务的命令审批记录。

关键字段：

- `implementation_id`
- `repair_round_id`
- `command`
- `command_hash`
- `reason`
- `impact`
- `risk`
- `status`
- `execution_output`
- `exit_code`
- `executed_at`
- `auto_review`
- `auto_reviewed_at`
- `source_commit_sha`
- `contract_fingerprint`
- `plan_fingerprint`

说明：

- 审批与计划/契约指纹绑定，避免计划变化后旧审批继续生效。

### `GitCheckpoint`

实现任务过程中的 Git 检查点。

关键字段：

- `implementation_id`
- `commit_sha`
- `branch`

## 七、项目级动作相关实体

### `ProjectActionRun`

项目级动作执行记录。

关键字段：

- `project_id`
- `job_id`
- `action_type`
- `instruction`
- `status`
- `stage`
- `plan`
- `excluded_files`
- `source_fingerprint`
- `impact_analysis`
- `branch`
- `commit_sha`
- `attempts`
- `max_attempts`
- `repair_attempts`
- `max_repairs`
- `last_failure`
- `repair_state`
- `repair_started_at`
- `auto_command_review`
- `solution_options`
- `selected_solution`

说明：

- 语义上是“项目级实现任务”。
- 与 `ImplementationRun` 平行，但作用范围更大。

### `ProjectActionRepairRound`

项目动作修复轮次。

关键字段：

- `project_action_id`
- `round_number`
- `diagnosis`
- `strategy`
- `evidence`
- `failure_signature`
- `patch_fingerprint`
- `plan`
- `validation_result`
- `progress`
- `status`

### `ProjectActionCommandRun`

项目动作执行过程中记录的命令输出。

### `ProjectActionCommandApproval`

项目动作的高风险命令审批记录。

结构与实现任务审批相近，但没有计划/契约指纹字段那样细的绑定信息。

## 八、初始化、扩展、分析与运行时实体

### `ProjectInitializationRun`

新项目初始化任务。

关键字段：

- `project_id`
- `root_scope_id`
- `job_id`
- `status`
- `design_fingerprint`
- `plan`
- `files`
- `branch`
- `commit_sha`

### `DesignExpansionRun`

递归设计扩展任务。

关键字段：

- `project_id`
- `root_scope_id`
- `job_id`
- `status`
- `max_depth`
- `node_limit`
- `auto_approve_descendants`
- `processed_nodes`
- `generated_scopes`
- `failed_branches`

### `RepositoryAnalysisRun`

已有仓库分析任务。

关键字段：

- `project_id`
- `root_scope_id`
- `job_id`
- `status`
- `progress`
- `message`
- `total_files`
- `processed_files`
- `discovered_nodes`
- `source_fingerprint`
- `evidence_snapshot`
- `failed_branches`

### `StartupConfig`

运行时启动配置。

关键字段：

- `project_id`
- `name`
- `command`
- `working_directory`
- `service_type`
- `sort_order`
- `detected`

说明：

- `detected=true` 表示系统自动识别出的配置。
- 用户修改后会转为非自动检测配置。

### `RuntimeSession`

一次启动会话。

关键字段：

- `project_id`
- `config_id`
- `status`
- `pid`
- `exit_code`
- `log_text`

## 九、上下文缓存

### `ContextSummaryCache`

用于缓存上下文摘要，避免反复为同一份内容做高成本总结。

关键字段：

- `project_id`
- `content_type`
- `source_fingerprint`
- `prompt_version`
- `source_refs`
- `summary`
- `token_estimate`

这是当前系统性能优化方向的一个信号。

## 主要实体关系

## `Project` 为根

- 一个 `Project` 有多个 `DesignScope`
- 一个 `Project` 有多个 `SharedCapability`
- 一个 `Project` 有多个 `Job`
- 一个 `Project` 有多个 `ProjectActionRun`
- 一个 `Project` 有多个 `ImplementationRun`
- 一个 `Project` 有多个 `RepositoryAnalysisRun`
- 一个 `Project` 有多个 `StartupConfig`

## 设计关系

- 一个 `DesignScope` 有多个 `DesignNode`
- 一个 `DesignScope` 有多个 `DesignEdge`
- 一个 `DesignScope` 有多个 `DesignRevision`
- 一个 `DesignScope` 可以有父 `DesignScope`
- 一个 `DesignScope` 可以关联多个 `ImplementationRun`

## 实现关系

- 一个 `ImplementationBatch` 有多个 `ImplementationRun`
- 一个 `ImplementationRun` 有多个 `CommandRun`
- 一个 `ImplementationRun` 有多个 `ImplementationRepairRound`
- 一个 `ImplementationRun` 有多个 `ImplementationCommandApproval`
- `ImplementationDependency` 连接多个 `ImplementationRun`

## 项目动作关系

- 一个 `ProjectActionRun` 有多个 `ProjectActionRepairRound`
- 一个 `ProjectActionRun` 有多个 `ProjectActionCommandRun`
- 一个 `ProjectActionRun` 有多个 `ProjectActionCommandApproval`

## 状态机观察

### 设计层级

常见流转：

`draft -> awaiting_approval -> approved -> implementing -> implemented`

或：

`approved -> stale`

或：

`implementing -> failed`

### 任务类

常见流转：

`queued -> running -> completed`

失败分支：

`running -> failed`

中断分支：

`running -> interrupted`

取消分支：

`queued/running -> cancelled`

### 实现执行细阶段

`ImplementationRun.stage` 用来表达更细粒度过程，例如：

- `queued`
- `preparing`
- `writing`
- `validating`
- `repairing`
- `solution_planning`
- `waiting_solution`
- `waiting_approval`
- `waiting_project_action`
- `integrating`
- `completed`
- `failed`

这使前端可以在相同 `JobStatus` 下展示更具体的执行语义。

## 建模特点总结

当前数据模型有几个明显特征：

- 广泛使用 JSON 字段来保存计划、快照、影响分析和失败上下文。
- 重要内容都带版本化能力，而不是简单覆盖写。
- 组件级任务和项目级任务分开建模，但结构对齐。
- `Job` 作为统一展示模型，减少前端任务展示复杂度。
- 设计、契约、实现、项目动作之间都通过指纹和快照保持一致性。

这种设计非常适合“可回放、可比较、可修复”的工程型工作台场景。
