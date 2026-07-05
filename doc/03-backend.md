# 后端设计

## 技术栈

后端位于 `apps/api`，当前技术栈包括：

- Python 3.12+
- FastAPI
- SQLAlchemy 2.x
- Alembic
- Pydantic / pydantic-settings
- uvicorn
- httpx
- keyring
- tree-sitter-language-pack

依赖定义见 [apps/api/pyproject.toml](/Users/bytedance/project/auto-Demand/apps/api/pyproject.toml:1)。

## 入口与启动

应用入口是 [apps/api/app/main.py](/Users/bytedance/project/auto-Demand/apps/api/app/main.py:1)。

`main.py` 主要做以下几件事：

- 初始化 FastAPI 应用。
- 注册 CORS。
- 在 `lifespan` 中执行迁移与恢复逻辑。
- 挂载所有路由模块。
- 暴露健康检查 `/api/health`。
- 提供 `/api/v1/events` WebSocket 事件流。
- 当 `apps/web/dist` 存在时，将编译后的前端静态资源直接挂载到 `/`。

这意味着 AutoDemand 在生产构建形态下可以由同一个后端进程同时提供 API 和前端静态页面。

## 配置体系

配置定义位于 [apps/api/app/config.py](/Users/bytedance/project/auto-Demand/apps/api/app/config.py:1)。

当前主要配置项：

- `AUTODEMAND_DATA_DIR`
- `AUTODEMAND_DATABASE_URL`
- `AUTODEMAND_DEFAULT_PROJECTS_ROOT`
- `AUTODEMAND_COMMAND_TIMEOUT_SECONDS`
- `AUTODEMAND_MAX_COMMAND_OUTPUT`
- `AUTODEMAND_RUN_MIGRATIONS`

系统会：

- 通过 `SettingsConfigDict(env_prefix="AUTODEMAND_")` 自动读取环境变量。
- 读取仓库根目录 `.env`。
- 在首次加载时自动创建 `data_dir`。

数据库默认值为：

```text
sqlite:///{data_dir}/autodemand.db
```

## 路由与职责

### `settings`

路径模块：[apps/api/app/routers/settings.py](/Users/bytedance/project/auto-Demand/apps/api/app/routers/settings.py:1)

职责：

- 读取与更新应用设置。
- 管理模型供应商配置。
- 将 API Key 存入 keyring。
- 在配置可用模型后恢复等待中的仓库分析任务。

### `projects`

路径模块：[apps/api/app/routers/projects.py](/Users/bytedance/project/auto-Demand/apps/api/app/routers/projects.py:1)

职责：

- 创建、读取、更新、删除项目。
- 导入/导出设计快照。
- 生成 intake。
- 初始化新项目骨架。
- 列出项目中的设计层级。
- 查看 Git 状态。
- 浏览本地目录用于选择项目路径。

创建项目时的关键分支：

- `kind == "new"`：要求填写目标，目录必须为空，自动初始化 Git 分支。
- `kind == "existing"`：目录必须存在，创建后自动启动仓库分析。

### `designs`

路径模块：[apps/api/app/routers/designs.py](/Users/bytedance/project/auto-Demand/apps/api/app/routers/designs.py:1)

职责：

- 生成根层级或子层级。
- 读取与更新某个设计图。
- 修复根架构层级结构。
- 批准层级。
- 重新设计当前层级。
- 查询修订历史并恢复版本。

约束：

- 正在实现中的层级不能再修改设计。
- 生成子层级必须指定来源节点。
- 递归批准前要求技术路线已批准。

### `workspace_features`

路径模块：[apps/api/app/routers/workspace_features.py](/Users/bytedance/project/auto-Demand/apps/api/app/routers/workspace_features.py:1)

职责：

- 技术路线的读写与批准。
- 共享能力管理。
- 能力候选处理。
- 递归设计扩展任务管理。

一个重要行为是 `sync_capabilities_from_repository()`：当项目已有仓库内容时，会尝试从可分析源码中识别函数、接口、类型等能力，并回填到能力目录。

### `repository_analyses`

路径模块：[apps/api/app/routers/repository_analyses.py](/Users/bytedance/project/auto-Demand/apps/api/app/routers/repository_analyses.py:1)

职责：

- 获取项目最新仓库分析任务。
- 发起分析。
- 重试失败分析。
- 恢复等待模型或中断状态的分析。

只有 `existing` 项目允许执行仓库分析。

### `implementations`

路径模块：[apps/api/app/routers/implementations.py](/Users/bytedance/project/auto-Demand/apps/api/app/routers/implementations.py:1)

这是后端最复杂的模块，职责包括：

- 生成单层级或递归实现计划。
- 审批批次或单任务。
- 排队执行实现任务。
- 保存命令运行记录。
- 保存修复轮次。
- 处理命令审批。
- 管理队列优先级、重试、取消和手动完成。
- 处理组件级方案升级为项目级动作。

### `project_actions`

路径模块：[apps/api/app/routers/project_actions.py](/Users/bytedance/project/auto-Demand/apps/api/app/routers/project_actions.py:1)

职责：

- 查询项目契约与接口文档。
- 返回项目动作目录。
- 预览和执行项目级动作。
- 管理项目动作的命令审批、自动审核与修复流程。
- 将实现工作台与项目动作工作台组合成统一的执行工作台视图。

### `change_sets`

路径模块：[apps/api/app/routers/change_sets.py](/Users/bytedance/project/auto-Demand/apps/api/app/routers/change_sets.py:1)

职责：

- 预览设计变更集。
- 应用设计变更。
- 切换当前变更集。
- 为变更集生成实现计划。
- 在同一变更集下切换实现计划版本。

### `action_requests`

路径模块：[apps/api/app/routers/action_requests.py](/Users/bytedance/project/auto-Demand/apps/api/app/routers/action_requests.py:1)

职责：

- 查看后台恢复/修复类动作请求。
- 重试失败动作请求。
- 取消排队或运行中的动作请求。

### `runtime`

路径模块：[apps/api/app/routers/runtime.py](/Users/bytedance/project/auto-Demand/apps/api/app/routers/runtime.py:1)

职责：

- 自动检测与管理启动配置。
- 启动、停止、重启运行时会话。
- 通过事件向前端流式传递运行日志。

## 核心服务拆解

### `repository_analysis.py`

主要职责：

- 扫描仓库文件结构。
- 识别语言分布。
- 排除常见生成文件。
- 提取文件级符号、导入关系、模块归属。
- 生成可用于设计根层级与能力目录的基础事实。

这个服务既做静态扫描，也在模型可用时补充更高层的结构理解。

### `initialization.py`

主要职责：

- 为新项目生成初始化计划。
- 校验文件操作合法性。
- 强制计划中包含 `README.md`。
- 在隔离 worktree 中落地初始化文件。
- 在集成前校验项目契约和本地引用。

初始化完成后会记录：

- 目标分支
- 提交 SHA
- 计划指纹
- 生成文件列表

### `project_actions.py`

主要职责：

- 定义项目动作目录 `ACTION_CATALOG`。
- 生成项目级任务计划。
- 校验文件操作与验证命令。
- 执行项目级文件修改与命令验证。
- 管理命令审批和修复轮次。
- 处理 `git_workspace` 这类仓库维护动作。

项目动作与实现任务共享不少验证与命令风险逻辑，但语义上属于更高粒度。

### `implementation.py`

虽然这里没有单独逐行展开，但从路由使用可以看出它负责：

- 生成实现计划
- 评估命令风险
- 执行实现任务
- 构造修复轮次
- 自动审核待审批命令
- 计算计划与命令指纹
- 刷新批次与依赖状态

这是“组件级执行引擎”。

### `workspace.py`

主要职责：

- 目录扫描
- 路径越界保护
- Git 分支与 worktree 管理
- Git 状态检查
- 清理系统临时文件

这个模块是所有“落地到文件系统”操作的安全边界。

## 后台任务模型

AutoDemand 当前没有独立 worker 进程，而是直接在 API 进程内部跑异步任务。

### 典型运行中的任务字典

代码中可见多个全局运行表：

- `running_tasks`：实现任务执行中的 `asyncio.Task`
- `queue_worker_task`：实现队列 worker
- `running_project_actions`
- `running_initializations`
- `running_analyses`
- `runtime_tasks`
- `runtime_processes`

这种设计的好处是实现简单，但要求应用在重启时主动恢复状态，否则数据库中的“running”任务会和真实执行状态不一致。

### 实现队列机制

实现队列由 `process_implementation_queue()` 驱动，大致逻辑是：

1. 从数据库取出可执行候选。
2. 跳过被项目级动作阻塞的任务。
3. 检查依赖任务是否已到终态。
4. 选择优先级更高、创建更早的任务。
5. 执行后根据状态决定是否自动重试。

这里的“终态”不仅包括成功，也包括失败和取消，因此依赖链不会因为一个失败任务永远卡死。

## 命令执行与审批

后端对命令执行有明确分级：

- 可直接执行
- 需要人工审批
- 禁止执行

审批记录分为两套：

- `ImplementationCommandApproval`
- `ProjectActionCommandApproval`

审批对象都保存：

- `command`
- `command_hash`
- `reason`
- `impact`
- `risk`
- `status`
- `execution_output`
- `exit_code`

实现任务还额外记录自动审核结果和计划/契约指纹，用于判断审批是否过时。

## 恢复与中断策略

后端对中断任务的恢复策略比较明确：

- 运行中的任务在启动时标记为 `interrupted`。
- 运行中的实现批次预览会被标记为失败并提示重新生成。
- 运行中的项目动作会记录 `ApplicationRestart` 失败原因。
- 运行中的 runtime session 直接转为中断。

这能保证前端不会长期看到“假 running”的脏状态。

## 数据校验策略

后端采用两层校验：

### Pydantic 层

例如：

- Provider URL 必须是合法 URL。
- token 上限和下限有边界。
- 共享能力分类会归一化。
- 外部能力必须提供入口和调用信息。
- 明文密码或 token 不允许进入能力 extras。

### 业务层

例如：

- 初始化文件路径不得越界。
- runtime 命令必须是单进程。
- 设计层级在实现中不能被修改。
- 旧 change set 的计划不能再次批准。
- 变更集只能作用于当前 checkout 的项目版本。

## 测试布局

后端测试位于 `apps/api/tests`，当前可见的测试主题包括：

- API 基础行为
- 上下文与安全
- 迁移
- 仓库分析
- 设计状态
- 实现工作台
- 项目动作
- 能力与变更集

这些测试覆盖方向说明后端的重点风险在于：

- 状态流正确性
- 数据库迁移兼容性
- 仓库分析输出结构
- 实现与项目动作的工作台逻辑

## 后端扩展建议

如果后续要扩展后端，建议遵循当前组织方式：

1. 新增业务能力时优先落到 `services/`，路由层保持薄。
2. 需要持久化状态时先设计 `models.py` 与 Alembic 迁移。
3. 面向前端新增接口时同步补充 `schemas.py` 与前端 `types.ts`。
4. 如果引入新的长任务，必须明确：
   - 中断后的恢复状态
   - 对应的 `Job` 展示方式
   - WebSocket 或轮询的刷新策略
5. 如果引入新的文件写入行为，必须复用路径约束与 worktree 隔离机制。
