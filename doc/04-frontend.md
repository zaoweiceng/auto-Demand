# 前端设计

## 技术栈

前端位于 `apps/web`，当前技术栈包括：

- React 19
- TypeScript
- Vite
- Ant Design
- TanStack Query
- Zustand
- React Flow（`@xyflow/react`）
- Vitest

依赖定义见 [apps/web/package.json](/Users/bytedance/project/auto-Demand/apps/web/package.json:1)。

## 入口与启动

前端入口主要包括：

- [apps/web/src/main.tsx](/Users/bytedance/project/auto-Demand/apps/web/src/main.tsx:1)
- [apps/web/src/App.tsx](/Users/bytedance/project/auto-Demand/apps/web/src/App.tsx:1)

`App.tsx` 是整个工作台的编排中心。它负责：

- 建立 WebSocket 事件订阅。
- 维护当前选中项目与选中层级。
- 发起主要数据查询。
- 组织侧边栏、画布、检查器和底部执行面板。
- 在关键任务运行时自动切换到底部执行标签页。

## 页面结构

从组件组织看，当前前端是一个单页面工作台，核心区域大致分为三列加底部面板：

- 左侧：项目与层级导航
- 中间：设计画布
- 右侧：检查器与属性编辑
- 底部：执行、队列、任务日志、运行时

对应核心组件如下：

- `ProjectSidebar`
- `DesignCanvas`
- `InspectorPanel`
- `ExecutionPanel`
- `QueuePanel`
- `TaskLog`
- `RuntimePanel`
- `SettingsModal`
- `NewProjectModal`
- `ProjectOverviewTabs`

## 状态管理

### 服务端状态

服务端状态主要由 TanStack Query 管理，`App.tsx` 中会发起一组核心查询：

- `settings`
- `providers`
- `projects`
- `scopes`
- `graph`
- `repositoryAnalysis`
- `jobs`
- `implementationWorkbench`
- `expansions`
- `projectActions`
- `actionRequests`

这些查询按是否选中项目、选中层级来决定启用与否，并对长任务类数据配置了轮询。

### 客户端本地状态

本地轻量状态由 [apps/web/src/store.ts](/Users/bytedance/project/auto-Demand/apps/web/src/store.ts:1) 中的 Zustand store 管理，保存内容主要包括：

- `selectedProjectId`
- `selectedScopeId`
- `selectedNode`
- `expandedNodeKeys`
- `jobs`
- `redesignPreview`

这个 store 只保存真正跨组件共享、但又不适合直接放在 query cache 中的工作台状态。

### 面板尺寸状态

面板尺寸通过 `utils/panelSizing.ts` 读写，持久化用户对：

- 左侧栏宽度
- 右侧检查器宽度
- 底部面板高度

的调整结果。

## 数据流

前端的数据流大致如下：

1. `App.tsx` 根据当前选中项目/层级发起 query。
2. 各子组件读取 query 结果或 Zustand 状态。
3. 用户操作后调用 `api.ts` 中的接口方法。
4. 后端写入数据库并发布事件。
5. 前端通过 WebSocket 收到事件，刷新相关 query cache。
6. 轮询机制作为事件丢失或页面刚进入时的补充同步手段。

这种实现方式的特点是：

- 一部分数据依赖事件推送。
- 一部分数据依赖定时轮询。
- 本地状态只保存 UI 选择和短期视图状态。

## API 客户端

API 客户端位于 [apps/web/src/api.ts](/Users/bytedance/project/auto-Demand/apps/web/src/api.ts:1)。

### 设计特点

- 使用统一 `request()` 封装 fetch。
- 默认加上 `Content-Type: application/json`。
- 自动透传 `Accept-Language`。
- 支持超时控制。
- 把服务端错误 detail 结构格式化为更适合 UI 展示的消息。

### 客户端覆盖范围

`api.ts` 已覆盖当前大多数后端能力，包括：

- 设置与 provider
- 项目增删改查
- intake 与初始化
- 设计生成/更新/批准/恢复
- 技术路线与共享能力
- 仓库分析
- 实现批次、实现任务、审批、重试、队列
- 项目动作与接口契约
- 变更集
- action request
- runtime 配置与 runtime session

这说明前端基本是“以 API 为中心”的架构，没有隐藏的直接状态写入路径。

## 事件同步

事件订阅位于 [apps/web/src/hooks/useEventStream.ts](/Users/bytedance/project/auto-Demand/apps/web/src/hooks/useEventStream.ts:1)。

### 连接方式

- 页面加载后建立到 `/api/v1/events` 的 WebSocket。
- 自动根据页面协议切换 `ws` / `wss`。

### 当前处理的事件

- `job.updated`
- `runtime.session.updated`
- `runtime.output`
- `design.expansion.updated`
- `implementation.workbench.updated`
- `project-actions.updated`
- `action-request.updated`
- `repository.analysis.updated`

### 前端处理策略

- `job.updated`：更新 store 中的 `jobs`，并失效 `jobs` 查询。
- `runtime.output`：直接把新输出拼接到对应 `RuntimeSession.log_text`。
- 其他事件主要触发相关 query 的失效重取。

这让前端避免了大量手工同步逻辑。

## 关键组件说明

### `ProjectSidebar`

职责：

- 展示项目列表。
- 展示项目下的设计层级树。
- 维护当前项目与层级选择。
- 提供项目概览入口。

### `DesignCanvas`

职责：

- 渲染当前层级的节点图与边。
- 支持布局与节点操作。
- 配合 React Flow 呈现设计结构。

这是整个工作台最核心的视觉区域。

### `InspectorPanel`

职责：

- 展示当前层级、节点或任务的详细信息。
- 提供设计内容编辑入口。
- 配合层级审批、重新设计、局部生成等操作。

### `ExecutionPanel`

职责：

- 展示当前实现任务的执行信息。
- 展示命令执行输出。
- 处理高风险命令的批准/拒绝。
- 显示修复状态、失败信息和修复方案。

### `QueuePanel`

职责：

- 查看实现批次、实现队列和项目级动作队列。
- 观察递归实现生成结果与任务排序。

### `RuntimePanel`

职责：

- 展示启动配置。
- 启动、停止、重启运行时会话。
- 查看实时输出日志。

### `SettingsModal`

职责：

- 管理默认项目目录。
- 管理模型供应商配置。
- 提示 keyring 是否可用。

### `NewProjectModal`

职责：

- 创建新项目或导入已有项目。
- 输入项目目标、描述、路径和项目类型。
- 可在创建时附带设计导入内容或能力目录初始值。

## 类型体系

前端类型定义集中在 [apps/web/src/types.ts](/Users/bytedance/project/auto-Demand/apps/web/src/types.ts:1)。

这里与后端实体高度对齐，重要类型包括：

- `Project`
- `DesignScope`
- `ScopeGraph`
- `Job`
- `ImplementationRun`
- `ImplementationBatch`
- `ProjectActionRun`
- `RepositoryAnalysis`
- `StartupConfig`
- `RuntimeSession`
- `SharedCapability`
- `TechnologyRoute`
- `InterfaceContractDocument`

这种“前后端类型镜像”方式的好处是协作成本低，但每次后端字段变更时都要同步维护前端类型。

## 国际化

前端存在 `i18n.ts` 和 `localization.ts`，请求时还会发送 `Accept-Language`。

当前项目明显以中文为主，但保留了语言扩展能力。后端的 `capture_ui_language` 中间件也会读取请求头并写入上下文，用于生成更符合当前 UI 语言的内容。

## 测试结构

前端当前包含以下测试方向：

- `api.test.ts`
- `store.test.ts`
- `utils/layout.test.ts`
- `utils/execution.test.ts`
- `utils/panelSizing.test.ts`
- `utils/scopeTree.test.ts`

这些测试说明前端更关注：

- API 请求封装
- store 行为
- 布局与尺寸算法
- 执行状态辅助逻辑
- 树结构辅助逻辑

目前没有看到大量组件级交互测试，这意味着复杂 UI 交互仍然更多依赖人工联调。

## 当前前端实现特点

### 优点

- 工作台结构清晰，组件职责分离明确。
- Query + 事件流的组合适合当前场景。
- API 封装较完整，错误处理统一。
- 前端类型与后端对齐度高。

### 限制

- `App.tsx` 承担了较多编排职责，后续继续扩展时可能变重。
- 一些数据仍依赖固定轮询，而非完全事件驱动。
- 组件内交互复杂度较高时，测试覆盖仍偏薄。

## 扩展建议

如果继续扩展前端，建议遵循以下原则：

1. 新的后端资源优先在 `api.ts` 增加方法，而不是散落在组件里直接 `fetch`。
2. 涉及多个面板共享的选择状态，优先放到 Zustand。
3. 涉及服务端数据同步的状态，优先放到 Query。
4. 长任务视图要同时考虑轮询与事件更新。
5. 涉及新实体时，同步扩展 `types.ts`，保持与后端 schema 一致。
