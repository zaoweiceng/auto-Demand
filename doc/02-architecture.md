# 系统架构

## 架构概览

AutoDemand 采用单仓库、前后端分离、数据本地存储的架构：

- 前端：`apps/web`，基于 React 19、TypeScript、Vite。
- 后端：`apps/api`，基于 FastAPI、SQLAlchemy、Alembic。
- 数据库：默认 SQLite，本地文件存储。
- 后台任务：在 API 进程内通过 `asyncio` 执行。
- 文件执行环境：优先使用 Git worktree 做隔离写入与验证。

可以把系统理解成 4 层：

1. 表现层：React 工作台、设计画布、执行面板、运行时面板。
2. 应用层：FastAPI 路由、Pydantic schema、状态协调。
3. 领域层：设计、实现、项目动作、仓库分析、契约、能力、工作区。
4. 基础设施层：SQLite、Git、worktree、文件系统、keyring、模型供应商 API。

## 目录级架构

### 后端目录

`apps/api/app` 的主要职责划分如下：

- `main.py`：应用启动、路由挂载、重启恢复、WebSocket 事件入口。
- `routers/`：对外 API，负责参数校验和错误码映射。
- `services/`：核心业务逻辑。
- `models.py`：数据库实体。
- `schemas.py`：请求响应模型与结构校验。
- `db.py`：数据库会话、Base、迁移初始化。
- `events.py`：进程内事件总线。
- `config.py`：应用配置。
- `secrets.py`：API Key 的 keyring 持久化。

### 前端目录

`apps/web/src` 的主要职责划分如下：

- `App.tsx`：全局页面编排与核心查询协调。
- `components/`：工作台 UI 面板。
- `api.ts`：API 请求与错误格式化。
- `store.ts`：跨组件共享的轻量状态。
- `hooks/useEventStream.ts`：WebSocket 实时同步。
- `utils/`：画布布局、面板尺寸、执行状态等工具逻辑。
- `types.ts`：前端消费的统一类型定义。

## 后端模块分层

### 路由层

当前主要路由模块：

- `settings.py`：设置与模型供应商管理。
- `projects.py`：项目创建、读取、删除、初始化、intake、目录浏览。
- `designs.py`：设计层级生成、编辑、审批、重设计、版本恢复。
- `workspace_features.py`：技术路线、共享能力、能力候选、递归扩展。
- `repository_analyses.py`：已有仓库分析任务。
- `implementations.py`：实现计划、批次、审批、队列和执行工作台。
- `project_actions.py`：项目级动作、契约、接口文档、执行工作台。
- `change_sets.py`：设计变更集与实现计划版本。
- `action_requests.py`：后台恢复动作请求的查看、重试、取消。
- `runtime.py`：启动配置与运行时会话。

### 服务层

按业务域看，最重要的服务包括：

- `design.py`：设计图生成、审批、快照、回滚、根架构修复。
- `implementation.py`：实现计划生成、命令风险评估、执行、修复。
- `project_actions.py`：项目级维护任务计划与执行。
- `repository_analysis.py`：已有代码仓库扫描、符号提取、结构分析。
- `workspace.py`：Git、worktree、目录扫描、路径校验、系统文件清理。
- `project_contracts.py`：项目契约快照、指纹与校验。
- `interface_contracts.py`：接口文档、延迟接口、联调准备检查。
- `capabilities.py`：共享能力去重、筛选、对齐与回写。
- `initialization.py`：新项目骨架初始化。
- `action_requests.py`：失败恢复或修复方案的后台执行编排。
- `llm.py` + `prompts.py`：模型调用与提示词。

## 关键架构机制

### 1. 生命周期恢复

应用启动时，`main.py` 的 `lifespan` 会执行以下恢复动作：

- 执行数据库迁移或建表。
- 修正遗留实现状态。
- 修复根架构层级。
- 把运行中的实现任务标记为 `interrupted`。
- 把运行中的实现预览批次标记为失败或中断。
- 把运行中的运行时会话、初始化任务、项目动作、仓库分析任务标记为中断。
- 清理托管的 worktree。
- 重启实现队列 worker。
- 恢复可继续的项目动作与 action request。

这说明系统对“应用重启中断长任务”这一场景有显式处理，而不是单纯依赖前端刷新。

### 2. 事件驱动前端刷新

后端通过 `events.py` 中的 `EventBus` 发布进程内事件，前端通过 `/api/v1/events` WebSocket 订阅事件。

当前常见事件包括：

- `job.updated`
- `runtime.session.updated`
- `runtime.output`
- `design.expansion.updated`
- `implementation.workbench.updated`
- `project-actions.updated`
- `action-request.updated`
- `repository.analysis.updated`

前端收到事件后，会选择性刷新 query cache，而不是全量重载页面。

### 3. 设计与实现解耦

设计层级和实现执行是两个分开的阶段：

- `DesignScope` 描述的是“系统应该如何分解”。
- `ImplementationRun` 描述的是“当前层级要如何落地到文件与命令”。
- `ProjectChangeSet` 描述的是“设计变动版本”。
- `ChangeSetPlanRevision` 描述的是“同一设计版本下不同实现计划版本”。

这种拆分让系统支持：

- 先设计、后实现。
- 同一设计版本反复生成实现方案。
- 在实现前做计划对比与审批。
- 在设计变更后保留旧计划历史。

### 4. 递归实现批次

对于一棵已审批的设计子树，系统可以生成 `ImplementationBatch`：

- `ImplementationBatch` 保存整批任务的设计快照与影响分析。
- `ImplementationRun` 保存每个层级的具体实现计划。
- `ImplementationDependency` 保存层级间执行依赖。

批次批准后，任务进入队列，由 `process_implementation_queue()` 根据优先级、依赖状态和项目动作阻塞关系逐个执行。

### 5. 项目级动作与组件级任务并存

AutoDemand 区分两种执行粒度：

- 组件级：`ImplementationRun`
- 项目级：`ProjectActionRun`

项目级动作解决的是跨模块问题，例如：

- 文档全量生成
- 仓库健康检查
- 契约修复
- 依赖审计
- CI/CD 配置
- Git 工作区整理

当组件级任务遇到边界冲突或跨模块问题时，可以升级为项目级动作，而不是强行让单组件越界修改。

### 6. 隔离执行模型

新项目初始化、实现任务和项目动作都会使用 `GitWorktreeTransaction` 一类工作区机制：

- 在临时 worktree 中写文件。
- 在隔离空间中执行验证命令。
- 成功后提交并集成回主仓库。
- 失败时保留失败信息，并尽量恢复主工作区状态。

这是整个系统安全性的核心。

## 核心工作流

### 工作流 1：项目创建

1. 用户创建项目。
2. 后端生成 `Project`，并执行目录扫描。
3. 如果是新项目，初始化空 Git 分支。
4. 如果未导入设计快照，则创建能力提取 action request。
5. 如果是已有项目，则自动启动仓库分析。

### 工作流 2：设计生成与审批

1. 基于项目生成根层级。
2. 针对某个节点继续生成子层级。
3. 用户编辑节点/边后保存。
4. 批准层级，记录 `Approval` 与 `DesignRevision`。
5. 如果递归批准，则自动创建 `DesignExpansionRun`。

### 工作流 3：递归扩展

1. 用户对已批准层级发起扩展。
2. 系统遍历待展开节点。
3. 生成子层级并继续向下扩展。
4. 失败分支记录在 `failed_branches` 中。
5. 前端通过事件刷新扩展进度。

### 工作流 4：实现执行

1. 用户对某层级或子树生成实现预览。
2. 后端生成实现计划和依赖关系。
3. 用户批准整批或单个层级。
4. 任务进入队列，按依赖顺序执行。
5. 若命令高风险，则转入审批等待。
6. 执行失败后生成修复方案或升级路径。
7. 执行成功后更新 scope 的实现状态。

### 工作流 5：项目级升级修复

当组件级任务无法在边界内完成时：

1. 系统生成方案选项。
2. 用户选择“升级为项目级任务”或“契约修复”。
3. 创建 `ProjectActionRun` 和对应 `Job`。
4. 后台生成项目级计划。
5. 项目动作进入独立执行流。

### 工作流 6：运行时管理

1. 系统自动检测项目中的启动命令候选。
2. 用户保存或修改 `StartupConfig`。
3. 启动时校验命令必须为单进程。
4. 创建 `RuntimeSession`。
5. 子进程输出通过事件流回前端。
6. 支持停止与重启会话。

## 安全设计

### 命令约束

运行时命令和实现验证命令都经过校验：

- 启动命令必须是单个进程。
- 实现命令会做风险分类。
- 禁止命令直接被阻断。
- 需要审批的命令进入待审批队列。

### 路径约束

多个模块都通过 `ensure_within` 这类逻辑保证：

- 文件写入不能逃逸出项目目录或 worktree 根目录。
- 运行时工作目录必须位于项目目录内。
- 计划中的路径必须是相对路径，不能包含 `..` 或绝对路径。

### 契约约束

项目初始化、实现和项目动作都会结合以下约束：

- 项目契约快照
- 接口契约文档
- 延迟接口记录
- 本地引用校验
- 作用域文件归属校验

这使系统不只是“写文件”，而是试图在结构边界内完成修改。

## 当前架构的优点与限制

### 优点

- 本地优先，搭建与使用成本低。
- 数据、执行和项目文件都在本地，便于审计。
- 设计、实现、修复三者闭环较完整。
- worktree 隔离降低了直接污染主工作区的风险。
- API、前端、数据模型之间的一致性较高。

### 限制

- 后台任务运行在 API 进程内，不适合极重的并发任务。
- SQLite 更适合单用户本地场景，不适合作为多节点共享状态中心。
- 事件总线是进程内实现，无法跨进程广播。
- 前端仍然依赖一定频率的轮询，WebSocket 事件不是唯一更新机制。

如果后续要走多用户或长期后台任务场景，需要把任务执行器、消息总线和数据库能力进一步拆分。
