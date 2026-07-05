# 重构指导文档

## 1. 先说结论

当前项目的主要问题不是技术栈老旧，也不是单点 bug，而是：

- **后端核心流程过度集中**：实现执行、项目动作、设计生成等流程堆在超大 service/router 中。
- **前端页面编排过度集中**：`App.tsx` 和几个超大面板组件同时承担查询、状态编排、交互、渲染、业务规则。
- **类型与协议重复承载职责**：后端 `models/schemas` 与前端 `types/api` 都在扩张，但缺少稳定边界。
- **任务状态流复杂但未被显式建模**：大量 `queued/running/failed/interrupted/...` 状态散落在路由、服务、前端刷新逻辑中。
- **文档比代码更“整齐”**，但代码真实复杂度主要集中在几个热点文件，维护成本会持续上升。

所以这次重构的目标不应是“统一风格”或“目录更好看”，而应是：

> **把系统从“按文件堆功能”重构为“按领域边界组织能力”，并把任务编排、状态机、读写模型从 UI 和路由里剥离出来。**

---

## 2. 本次分析基于什么事实

### 2.1 仓库结构

项目是前后端同仓：

- 后端：`/Users/bytedance/project/auto-Demand/apps/api`
- 前端：`/Users/bytedance/project/auto-Demand/apps/web`
- 文档：`/Users/bytedance/project/auto-Demand/doc`

### 2.2 代码体量热点

后端 `apps/api/app` 约 **21636 行**，热点文件：

- `services/implementation.py`：**4024 行**
- `routers/implementations.py`：**2197 行**
- `services/project_actions.py`：**1792 行**
- `services/repository_analysis.py`：**1210 行**
- `services/design.py`：**1121 行**
- `schemas.py`：**1109 行**
- `models.py`：**735 行**

前端 `apps/web/src` 约 **11809 行**，热点文件：

- `App.tsx`：**1093 行**
- `components/ProjectOverviewTabs.tsx`：**1494 行**
- `components/InspectorPanel.tsx`：**1383 行**
- `components/ExecutionPanel.tsx`：**980 行**
- `components/QueuePanel.tsx`：**744 行**
- `api.ts`：**626 行**
- `types.ts`：**782 行**

### 2.3 当前架构事实

项目当前是单体应用：

- FastAPI + SQLAlchemy + SQLite
- React + TanStack Query + Zustand
- 长任务在 API 进程内用 `asyncio` 驱动
- WebSocket 事件 + Query 轮询并存
- Git worktree 负责隔离执行

这意味着：

- **短期不应该拆微服务**，那会把问题从“代码边界不清”升级成“分布式复杂度”。
- 真正该先做的是**单体内部模块化**。

---

## 3. 问题本质

## 3.1 后端问题本质：流程编排和领域规则混在一起

以实现链路为例：

- 路由层不只是入参校验，还承担了工作台拼装、任务控制、审批动作、重试分支。
- `implementation.py` 不只是“实现服务”，而是同时包含：
  - 计划生成
  - 依赖关系处理
  - 队列调度
  - 命令审核
  - 执行落库
  - 失败修复
  - 部分状态机推进

这类文件继续增长的根因不是“代码写得不优雅”，而是：

> **系统把“一个领域”错当成“一个文件”。**

实际上，“实现”不是一个模块，而是至少 6 个子问题：

1. 计划生成
2. 批次与依赖建模
3. 执行调度
4. 命令审核
5. 修复与重试
6. 工作台读模型聚合

这些东西生命周期不同、变化频率不同、测试方式不同，不该继续锁死在一个文件里。

## 3.2 前端问题本质：页面组件承担了应用层职责

`App.tsx` 当前同时负责：

- 多个 Query 的创建与协调
- 默认选择逻辑
- 执行面板切换逻辑
- 失效刷新逻辑
- mutation 成功/失败反馈
- 布局状态
- 页面装配

这说明前端缺的不是更多组件，而是：

> **缺少“页面级容器 + 领域 hooks + 视图组件”三层分离。**

现在很多组件名虽然叫 Panel，但其实仍然是“页面子系统”。

## 3.3 状态问题本质：同一个业务状态被多个机制重复表达

系统当前同时存在：

- 数据库状态
- Job 状态
- 事件推送状态
- Query 轮询同步状态
- Zustand 的局部缓存状态
- 组件内部 UI 状态

问题不在于状态多，而在于：

- 哪个是**源状态**不够清楚
- 哪些状态是**派生状态**不够清楚
- 哪些事件应该触发哪些刷新，主要靠散落的经验代码

这会导致两个后果：

1. 改一个状态流时，不知道要改几处。
2. 出现“界面没更新 / 更新过度 / 状态打架”时，很难定位根因。

## 3.4 协议问题本质：接口模型正在变成隐性耦合层

`schema.py`、前端 `types.ts`、`api.ts` 都很大，说明：

- 接口已足够复杂；
- 但还没有形成按领域拆分的 API 协议边界；
- 同一对象在不同上下文下可能携带过多字段。

结果是：

- 前端拿到“超大对象”后自己做判断；
- 路由容易返回“工作台专用聚合响应”；
- 后端内部模型变化容易传导到前端。

---

## 4. 重构目标

重构目标按优先级排序：

### P0：降低变更风险

- 一个需求改动不再需要同时碰 5 个热点文件。
- 实现链路与项目动作链路可以各自演进。
- 前端页面逻辑与展示逻辑拆开。

### P1：建立稳定边界

- 后端按领域拆成可测试模块。
- 前端按“容器 / hook / 纯展示组件”分层。
- 状态流定义清楚：源状态、派生状态、同步机制分开。

### P2：为后续演进做准备

- 后续若要引入独立 worker、任务表重构、统一事件协议，不需要再次大拆。
- 文档能映射真实代码结构，而不是停留在概念层。

### 非目标

这次重构**不建议**同时做以下事情：

- 不拆微服务
- 不更换主技术栈
- 不把 SQLite 换成别的数据库
- 不同时重写全部 UI
- 不追求“一次性彻底重构”

原因很简单：这些都不能直接解决当前主要问题——**边界不清**。

---

## 5. 建议的目标结构

## 5.1 后端目标结构

建议从“按文件堆功能”改成“按领域组织”。

### 建议目录

```text
apps/api/app/
  api/
    routers/
      settings.py
      projects.py
      designs.py
      implementations.py
      project_actions.py
      runtime.py
      ...
    schemas/
      common.py
      settings.py
      projects.py
      designs.py
      implementations.py
      project_actions.py
      runtime.py
  domain/
    projects/
    designs/
    capabilities/
    repository_analysis/
    implementations/
      planner.py
      batching.py
      queue.py
      executor.py
      command_review.py
      recovery.py
      workbench.py
    project_actions/
      planner.py
      executor.py
      recovery.py
      workbench.py
    runtime/
    contracts/
  infra/
    db/
    git/
    llm/
    events/
    secrets/
    filesystem/
  models/
    ...
  main.py
```

### 设计原则

- `api/routers`：只做 HTTP 协议转换。
- `api/schemas`：按领域拆分请求/响应模型。
- `domain/*`：放业务规则与流程编排。
- `infra/*`：放 Git、LLM、事件、文件系统等技术细节。
- `models/`：只保留持久化实体，不承接业务流程。

## 5.2 前端目标结构

建议前端按“页面容器 + 领域 hooks + 展示组件 + 服务”拆。

### 建议目录

```text
apps/web/src/
  app/
    AppShell.tsx
    routes.ts
  pages/
    workspace/
      WorkspacePage.tsx
      useWorkspacePage.ts
      useWorkspaceQueries.ts
  features/
    projects/
    designs/
    implementations/
    project-actions/
    runtime/
    settings/
  components/
    ui/
    layout/
  services/
    api/
      client.ts
      projects.ts
      designs.ts
      implementations.ts
      projectActions.ts
      runtime.ts
  store/
    workspace.ts
  hooks/
    useEventStream.ts
  types/
    api.ts
    domain.ts
```

### 设计原则

- 页面文件只负责“当前页拼装”。
- 领域 hooks 负责 query/mutation 和页面业务逻辑。
- 纯组件只接受 props，不知道 query key 和接口细节。
- API 客户端按领域拆文件，不保留超大 `api.ts`。

---

## 6. 分阶段重构方案

## 阶段 1：先切最危险热点，不改行为

### 目标

先把最容易继续失控的文件拆开，但不改变外部行为。

### 任务

#### 后端

1. 拆 `schemas.py`
   - 按 settings / projects / designs / implementations / project_actions / runtime 拆文件。
   - 先保留对外导出兼容层，避免一次改爆全项目。

2. 拆 `services/implementation.py`
   - 第一批建议拆出：
     - `implementation_planner.py`
     - `implementation_queue.py`
     - `implementation_executor.py`
     - `implementation_command_review.py`
     - `implementation_recovery.py`
     - `implementation_workbench.py`
   - 原文件先变成 façade，逐步迁移函数。

3. 拆 `routers/implementations.py`
   - 按“预览/审批/执行/队列/命令审核/工作台”分段迁移。
   - 若短期不便拆成多个 router 文件，至少先拆内部 handler 函数和依赖服务。

4. 把 `main.py` 中恢复逻辑抽到独立模块
   - 如 `app/bootstrap/recovery.py`
   - `lifespan` 只做编排，不承载细节。

#### 前端

1. 拆 `api.ts`
   - 先拆为：
     - `services/api/client.ts`
     - `services/api/projects.ts`
     - `services/api/designs.ts`
     - `services/api/implementations.ts`
     - `services/api/projectActions.ts`
     - `services/api/runtime.ts`

2. 拆 `App.tsx`
   - 至少拆出：
     - `useWorkspaceQueries`
     - `useWorkspaceSelection`
     - `useExecutionNavigation`
     - `WorkspaceLayout`
   - `App.tsx` 最终只保留页面装配。

3. 拆大面板组件
   - `ProjectOverviewTabs.tsx`
   - `InspectorPanel.tsx`
   - `ExecutionPanel.tsx`
   - `QueuePanel.tsx`
   - 每个面板优先分成：容器组件 + 展示子组件。

### 完成标准

- 行为不变。
- 测试通过。
- 热点文件明显瘦身。
- 新功能开发不再继续往原巨型文件里塞。

## 阶段 2：显式化状态机和读写边界

### 目标

让“谁负责推进状态”这件事变清楚。

### 任务

#### 后端

1. 统一任务状态推进入口
   - 为实现任务、项目动作、仓库分析分别建立状态迁移函数。
   - 禁止在各处直接随意改 `status/stage/message`。

2. 建立读模型组装器
   - 工作台接口返回的数据由专门 assembler/builders 负责。
   - 路由不直接拼复杂 JSON。

3. 把事件发布集中化
   - 明确：哪些领域事件会发什么 event payload。
   - 不让事件发布散落在任意服务函数末尾。

#### 前端

1. 明确服务端状态与本地状态边界
   - 服务端真相：TanStack Query
   - UI 选择状态：Zustand
   - 组件局部交互状态：useState
   - 禁止 Zustand 再缓存服务端列表真相

2. 收敛查询失效策略
   - 事件 -> 统一 dispatcher -> query invalidation 规则表
   - 不再在 `useEventStream.ts` 中不断堆 if 分支

3. 引入视图模型层
   - 对复杂工作台数据先做 selector/mapper，再交给组件
   - 减少组件内的业务判断

### 完成标准

- 状态变更路径可追踪。
- WebSocket 与轮询边界清楚。
- UI 刷新问题更容易定位。

## 阶段 3：抽象共享内核

### 目标

把跨领域重复逻辑抽成稳定内核。

### 任务

1. 统一 Job / Run / Approval / Retry 的共性模型
2. 抽公共错误模型和用户可见错误翻译
3. 抽 Git worktree 执行内核
4. 抽 LLM 调用边界与 prompt 生成边界
5. 为 capability / contract / repository analysis 建立更稳定的领域服务接口

### 完成标准

- 跨领域代码复用提升。
- 新增一个任务型流程时，不需要复制旧链路。

---

## 7. 推荐优先重构顺序

如果只允许做最小成本、最大收益的顺序，建议如下：

1. **前端 `api.ts` 拆分**
2. **前端 `App.tsx` 拆分**
3. **后端 `schemas.py` 拆分**
4. **后端 `services/implementation.py` 拆分**
5. **后端 `routers/implementations.py` 拆分**
6. **前端事件刷新逻辑收敛**
7. **后端状态机显式化**
8. **项目动作链路按同样模式拆分**

原因：

- 前 3 项风险较低，能先建立新结构。
- `implementation` 链路是最大热点，必须拆，但应放在结构准备好之后。
- 一开始就碰状态机，风险太高；应先拆壳，再收口状态。

---

## 8. 每个重点模块的具体重构建议

## 8.1 `apps/api/app/services/implementation.py`

### 当前问题

一个文件承载过多责任，已经明显超过“可安全修改”的规模。

### 建议拆法

- `planner.py`：计划生成、影响分析、scope 任务生成
- `dependencies.py`：批次依赖关系
- `queue.py`：入队、优先级、调度判断
- `executor.py`：实际执行、命令运行、文件修改
- `command_review.py`：命令风险评估、审批、自动审核
- `repair.py`：失败修复、重试建议、升级路径
- `workbench.py`：工作台查询聚合
- `state_machine.py`：状态推进约束

### 原则

先机械拆分，再抽象接口。不要一边拆一边大改语义。

## 8.2 `apps/api/app/routers/implementations.py`

### 当前问题

路由层可能已经混入应用服务职责。

### 建议拆法

按 use case 拆：

- `preview_routes.py`
- `approval_routes.py`
- `queue_routes.py`
- `execution_routes.py`
- `command_review_routes.py`
- `workbench_routes.py`

若短期不拆物理文件，也至少拆内部依赖函数。

### 原则

每个接口只做三件事：

1. 收参
2. 调用用例
3. 映射响应

## 8.3 `apps/web/src/App.tsx`

### 当前问题

页面入口已经是“隐形应用层”。

### 建议拆法

- `useWorkspaceBootstrapping`
- `useWorkspaceQueries`
- `useWorkspaceMutations`
- `useWorkspaceBottomPanel`
- `WorkspacePage`
- `WorkspaceLayout`

### 原则

`App.tsx` 最终不应该知道太多 query 细节，更不该知道每个 mutation 成功后要失效哪些 key。

## 8.4 `apps/web/src/hooks/useEventStream.ts`

### 当前问题

事件处理分支不断增长，会变成前端版总线黑洞。

### 建议拆法

- `eventTypes.ts`
- `eventDispatcher.ts`
- `eventInvalidationMap.ts`
- `runtimeCacheUpdaters.ts`

### 原则

把“事件分类”和“缓存处理策略”从 hook 本体分离。

## 8.5 `apps/web/src/api.ts`

### 当前问题

接口客户端集中是方便，但 600+ 行后已经开始阻碍按领域演进。

### 建议拆法

保留一个总导出层，但内部按领域拆文件。

### 原则

- `client.ts` 只保留 request/error 基础设施
- 领域 API 各自维护自己的 payload/type 映射

---

## 9. 测试策略

重构如果没有测试护栏，最后一定退化成“凭感觉改”。

### 9.1 后端

优先补以下测试：

1. 实现批次生成
2. 依赖排序
3. 状态推进
4. 命令审核
5. 失败重试/中断恢复
6. 项目动作升级路径

### 9.2 前端

优先补以下测试：

1. 页面初始化选择逻辑
2. 事件驱动刷新逻辑
3. 执行面板 tab 自动切换逻辑
4. 关键面板 selector / mapper
5. API error 格式化

### 9.3 原则

- 先测热点，不追求全覆盖。
- 测试重点不是 UI 像素，而是**状态和流程是否稳定**。

---

## 10. 风险与规避

## 风险 1：一边拆文件一边改业务逻辑

### 结果

很难知道回归是“拆坏了”还是“逻辑改错了”。

### 规避

第一阶段坚持“只搬家，不改含义”。

## 风险 2：过早抽象公共层

### 结果

抽出一堆看似优雅但实际无用的 base/service/utils。

### 规避

先按领域拆，再看重复点，最后再抽象。

## 风险 3：前端继续把业务逻辑塞回组件

### 结果

拆了目录，没拆职责。

### 规避

强制区分：

- hook = 业务逻辑
- component = 展示与交互
- service = 接口访问

## 风险 4：想一次性重构全部热点

### 结果

周期长、回归重、容易半途而废。

### 规避

按链路切片，每次只吃一个高价值问题。

---

## 11. 建议的执行计划

### 第一周

- 拆前端 `api.ts`
- 拆前端 `App.tsx`
- 建立前端新目录骨架

### 第二周

- 拆后端 `schemas.py`
- 抽 `main.py` 恢复逻辑
- 给 implementation 链路补最关键测试

### 第三周

- 拆 `services/implementation.py` 第一批模块
- 拆 `routers/implementations.py` 中的工作台与审批逻辑

### 第四周

- 收敛前端事件刷新
- 显式化实现链路状态推进
- 评估 project_actions 是否按同模式继续拆

---

## 12. 重构完成后的验收标准

重构是否成功，不看目录是否漂亮，看下面这些是否成立：

1. 新增一个实现链路需求时，不需要修改 `implementation.py` 巨型文件多个远端区域。
2. 前端页面入口不再直接承载十几个 query 和 mutation 编排。
3. 任务状态推进有统一入口，不再到处手改状态字段。
4. 事件刷新策略可以集中查看，而不是散落在各组件和 hook 中。
5. 文档能明确映射到真实模块边界。
6. 至少 3 个当前热点文件体量下降 40% 以上。

---

## 13. 最后建议

如果只做一句建议，就是：

> **先拆“实现链路”和“页面编排”，别急着抽象平台。**

因为当前真正拖慢开发速度的，不是缺少统一框架，而是：

- 改实现链路要钻 4000 行文件；
- 改工作台要钻 1000 行页面入口；
- 改状态流不知道哪里才是源头。

先把这些根因拆开，后面才有资格谈更高级的架构优化。
