# API 说明

## 总体约定

- API 前缀：`/api/v1`
- 健康检查：`/api/health`
- 事件流：`/api/v1/events`（WebSocket）
- 主要响应格式：JSON
- 主要错误语义：
  - `400`：参数或业务输入非法
  - `404`：资源不存在
  - `409`：状态冲突，例如正在实现中不能修改设计
  - `422`：请求体校验失败

前端客户端实现位于 [apps/web/src/api.ts](/Users/bytedance/project/auto-Demand/apps/web/src/api.ts:1)，后端路由位于 `apps/api/app/routers/`。

## 1. Settings 与 Provider

### 设置

- `GET /settings`
  - 读取默认项目目录、数据目录、keyring 可用性
- `PUT /settings`
  - 更新默认项目目录

### 模型供应商

- `GET /providers`
  - 列出模型供应商
- `POST /providers`
  - 创建并激活一个模型供应商
- `PUT /providers/{provider_id}`
  - 更新并激活指定供应商
- `DELETE /providers/{provider_id}`
  - 删除供应商及对应 keyring 密钥

说明：

- 当前实现中创建/更新供应商时会将其他 provider 标记为非激活。
- 当 provider 配置完成后，系统会尝试恢复等待模型的仓库分析任务。

## 2. Project

### 项目增删改查

- `GET /projects`
- `POST /projects`
- `GET /projects/{project_id}`
- `PATCH /projects/{project_id}`
- `DELETE /projects/{project_id}`

`POST /projects` 支持的关键输入包括：

- `name`
- `goal`
- `description`
- `path`
- `kind`: `new` 或 `existing`
- `share_repository_context`
- `capabilities`
- `design_import`

行为特征：

- `new` 项目会检查目录必须为空，并创建 Git 分支。
- `existing` 项目创建后会自动触发仓库分析。

### 项目设计导出与导入相关

- `GET /projects/{project_id}/design-export`

这个接口返回项目元数据、brief、plan、technology、capabilities 和全部设计层级快照，用于备份或迁移。

### 项目 intake

- `POST /projects/{project_id}/intake`
  - 生成项目 brief、plan 和 technology
- `GET /projects/{project_id}/intake`
  - 获取最新 intake 结果

### 项目初始化

- `GET /projects/{project_id}/initialization`
  - 读取最新初始化任务
- `POST /projects/{project_id}/initialize`
  - 发起新项目初始化

说明：

- 只有新项目并且已有合格设计时才能初始化。
- 初始化成功后会返回分支与提交信息。

### 项目层级与目录辅助

- `GET /projects/{project_id}/scopes`
  - 返回项目层级列表，包含 display parent/depth 这类前端展示辅助字段
- `GET /projects/{project_id}/git/status`
  - 返回当前项目 Git 状态
- `GET /filesystem/directories`
  - 浏览可选目录，供导入项目时选择路径

## 3. Design

### 设计生成

- `POST /projects/{project_id}/scopes/generate`
  - 生成根层级
- `POST /scopes/{scope_id}/generate`
  - 基于某个来源节点生成子层级

### 设计读取与保存

- `GET /scopes/{scope_id}`
  - 读取某层级图数据
- `PUT /scopes/{scope_id}`
  - 保存层级图数据

### 设计修复与审批

- `POST /scopes/{scope_id}/normalize-root-architecture`
  - 修复根架构层级
- `POST /scopes/{scope_id}/approve`
  - 批准层级，支持递归选项
- `POST /scopes/{scope_id}/redesign`
  - 按自然语言指令重新设计

### 设计历史

- `GET /scopes/{scope_id}/revisions`
- `POST /scopes/{scope_id}/revisions/{revision_id}/restore`

## 4. Workspace Features

### 技术路线

- `GET /projects/{project_id}/technology`
- `PUT /projects/{project_id}/technology`
- `POST /projects/{project_id}/technology/approve`

### 共享能力

- `GET /projects/{project_id}/capabilities`
- `POST /projects/{project_id}/capabilities`
- `GET /capabilities/{capability_id}/instructions`
- `PUT /capabilities/{capability_id}`
- `DELETE /capabilities/{capability_id}`

说明：

- `GET /projects/{project_id}/capabilities` 会触发与仓库内容的同步回填。

### 能力候选

- `GET /projects/{project_id}/capability-candidates`
- `POST /capability-candidates/{candidate_id}/accept`
- `POST /capability-candidates/{candidate_id}/reject`

### 递归设计扩展

- `GET /projects/{project_id}/expansions`
- `POST /expansions/{run_id}/retry`

扩展任务通常由审批后的递归生成链路触发，而不是所有时候都直接由用户新建。

## 5. Repository Analysis

- `GET /projects/{project_id}/repository-analysis`
- `POST /projects/{project_id}/repository-analysis`
- `POST /repository-analyses/{run_id}/retry`
- `POST /repository-analyses/{run_id}/resume`

说明：

- 只有导入的已有项目可以启动仓库分析。
- `resume` 适用于等待模型、静态分析已完成但未继续、或中断状态。

## 6. Implementation

`implementations.py` 的接口数量最多，这里按业务分组说明。

### 实现批次预览与审批

- `POST /scopes/{scope_id}/implementation-batches/preview`
  - 为某个层级生成递归实现计划预览
- `POST /implementation-batches/{batch_id}/retry-preview`
  - 按修改意见重新生成批次预览
- `POST /implementation-batches/{batch_id}/retry-tasks`
  - 重试批次中失败/中断/取消的任务
- `GET /implementation-batches/{batch_id}`
  - 读取批次详情
- `GET /scopes/{scope_id}/implementation-batch`
  - 获取某个 scope 最新相关批次
- `POST /implementation-batches/{batch_id}/scopes/{scope_id}/regenerate`
  - 只重生成批次中的某个 scope 计划
- `POST /implementation-batches/{batch_id}/approve`
  - 批准整批执行
- `POST /implementation-batches/{batch_id}/scopes/{scope_id}/approve`
  - 批准该 scope 及其依赖闭包执行

### 实现任务重试与读取

- `POST /implementations/{run_id}/retry`
- `POST /jobs/{job_id}/retry-implementation`
- `GET /implementations/{run_id}`
- `POST /implementations/{run_id}/complete`
  - 手动将任务标记为完成

### 工作台与队列

- `GET /projects/{project_id}/implementation-workbench`
  - 返回实现任务、命令、修复轮次、审批信息
- `GET /implementations/queue`
  - 查看全局或按项目过滤的实现队列
- `PATCH /implementations/{run_id}/queue`
  - 更新优先级、最大重试次数

### 自动命令审核与审批

- `PATCH /implementations/{run_id}/auto-command-review`
  - 开启或关闭实现任务的自动命令审核
- `POST /implementation-command-approvals/{approval_id}/approve`
- `POST /implementation-command-approvals/{approval_id}/reject`

### 任务日志与取消

- `GET /jobs`
- `POST /jobs/log`
- `POST /jobs/{job_id}/cancel`
- `POST /dismiss/{run_id}`
  - 将失败/中断/取消的实现任务从队列视角中移除

### 方案升级与修复

该路由模块还包含一组用于修复方案生成和选择的接口，主要职责是：

- 让用户在失败后选择系统推荐方案或自定义方案
- 在需要时将组件级问题升级为项目级动作
- 生成新的修复轮次或审批项

这部分接口较多，建议在具体联调时结合前端 `api.ts` 搜索 `solution`、`repair`、`approveImplementationCommand` 相关方法查看。

## 7. Project Actions

### 契约与接口文档

- `GET /projects/{project_id}/contract`
- `GET /projects/{project_id}/interface-contracts`
- `POST /projects/{project_id}/interface-contracts/rebuild`

### 项目动作目录与列表

- `GET /projects/{project_id}/actions/catalog`
- `GET /projects/{project_id}/project-actions`
- `GET /projects/{project_id}/execution-workbench`

其中 `actions/catalog` 会返回每类动作的：

- 标题与描述
- 是否可执行
- 阻塞原因
- readiness 信息
- 是否已经存在目标产物
- 最近一次执行记录

### 项目动作执行

- `POST /projects/{project_id}/actions/preview`
  - 生成动作计划草稿
- `GET /project-actions/{run_id}`
  - 读取单个动作详情
- `POST /project-actions/{run_id}/regenerate`
  - 根据额外意见重新生成计划
- `POST /project-actions/{run_id}/approve`
  - 批准执行
- `POST /project-actions/{run_id}/retry`
  - 重试失败动作
- `PATCH /project-actions/{run_id}/auto-command-review`
  - 设置自动命令审核

### 项目动作审批与方案选择

- `POST /project-action-command-approvals/{approval_id}/approve`
- `POST /project-action-command-approvals/{approval_id}/reject`
- `POST /project-actions/{run_id}/select-solution`

说明：

- 项目动作也有与实现任务类似的修复方案机制。

## 8. Change Sets

- `GET /projects/{project_id}/change-sets`
- `POST /projects/{project_id}/change-sets/preview`
- `POST /change-sets/{change_set_id}/apply`
- `POST /projects/{project_id}/change-sets/{change_set_id}/checkout`
- `POST /change-sets/{change_set_id}/implementation-plan`
- `GET /change-sets/{change_set_id}/implementation-plans`
- `POST /change-set-plan-revisions/{revision_id}/checkout`

说明：

- change set 是设计版本控制层。
- implementation plan revision 是同一设计版本下的实现计划版本控制层。

## 9. Action Requests

- `GET /action-requests/{action_id}`
- `GET /projects/{project_id}/action-requests`
- `POST /action-requests/{action_id}/retry`
- `POST /action-requests/{action_id}/cancel`

适用场景：

- 失败恢复
- 后台修复计划生成
- 幂等动作重复提交保护

## 10. Runtime

### 启动配置

- `GET /projects/{project_id}/startup-configs`
- `POST /projects/{project_id}/startup-configs`
- `PUT /startup-configs/{config_id}`
- `DELETE /startup-configs/{config_id}`

说明：

- 系统会自动检测项目中的前端/后端启动候选。
- 用户也可以自定义配置。
- 命令必须通过后端的“单进程启动命令”校验。

### 运行时会话

- `GET /projects/{project_id}/runtime-sessions`
- `POST /startup-configs/{config_id}/start`
- `POST /runtime-sessions/{session_id}/stop`
- `POST /runtime-sessions/{session_id}/restart`

运行中输出不会通过 HTTP 拉取流式返回，而是通过 WebSocket 事件送到前端。

## 11. WebSocket 事件

连接地址：

- `GET ws(s)://<host>/api/v1/events`

当前主要事件类型：

- `job.updated`
- `runtime.session.updated`
- `runtime.output`
- `design.expansion.updated`
- `implementation.workbench.updated`
- `project-actions.updated`
- `action-request.updated`
- `repository.analysis.updated`

事件用途：

- 推送任务状态
- 推送 runtime 日志
- 触发前端失效并刷新相关 query

## 12. 前端调用建议

如果要新增前端功能，建议遵循当前 API 设计方式：

1. 所有请求统一经 `api.ts`。
2. 明确区分：
   - 查询接口
   - 计划生成接口
   - 执行批准接口
   - 状态恢复/重试接口
3. 长任务类资源在 UI 中同时结合：
   - 初次查询
   - 周期轮询
   - WebSocket 事件

## 13. 联调注意点

- 不少接口是强状态约束的，`409` 很常见，前端要把它视作正常业务冲突而非系统故障。
- 计划生成类接口和执行类接口要分开理解：预览不等于执行。
- runtime 和 implementation 都会产生日志，但属于不同数据模型，不能混用。
- 如果切换 change set 或 plan revision，旧审批可能会自动失效。
