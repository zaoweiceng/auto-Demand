# 开发与运维

## 环境要求

当前项目运行依赖以下工具：

- Node.js 20+
- pnpm
- Python 3.12+
- uv
- Git

如果使用根目录的启动脚本，还需要：

- `lsof`

因为 [scripts/start-dev.sh](/Users/bytedance/project/auto-Demand/scripts/start-dev.sh:1) 会先检查端口占用。

## 仓库工作区结构

项目是一个前后端同仓 monorepo：

- 根目录通过 `pnpm-workspace.yaml` 管理 workspace。
- `apps/api` 是 Python 后端，依赖通过 `uv` 管理。
- `apps/web` 是前端应用，依赖通过 `pnpm` 管理。

根脚本定义见 [package.json](/Users/bytedance/project/auto-Demand/package.json:1)。

## 常用命令

### 安装依赖

```bash
pnpm install
uv sync --project apps/api --dev
```

### 数据库迁移

```bash
uv run --project apps/api alembic -c apps/api/alembic.ini upgrade head
```

### 启动开发环境

```bash
pnpm dev
```

这会同时启动：

- API：`http://127.0.0.1:8000`
- Web：`http://127.0.0.1:5173`

### 分别启动前后端

```bash
pnpm dev:api
pnpm dev:web
```

### 脚本化后台启动

```bash
pnpm start:dev
```

该命令会：

1. 检查 `pnpm`、`uv`、`lsof`。
2. 检查 8000 和 5173 端口占用。
3. 执行 `pnpm install`。
4. 执行 `uv sync --project apps/api --dev`。
5. 执行 Alembic 迁移。
6. 后台启动 API 和 Web。
7. 将 PID 与日志写入 `.autodemand/`。

停止脚本：

```bash
pnpm stop:dev
```

脚本实现见：

- [scripts/start-dev.sh](/Users/bytedance/project/auto-Demand/scripts/start-dev.sh:1)
- [scripts/stop-dev.sh](/Users/bytedance/project/auto-Demand/scripts/stop-dev.sh:1)

## 构建与测试

### 构建前端

```bash
pnpm build
```

### 全量测试

```bash
pnpm test
```

### 分别运行测试

```bash
pnpm --dir apps/web test
uv run --project apps/api pytest
```

### Lint

```bash
pnpm lint
```

这会执行：

- 前端 ESLint
- 后端 Ruff

## 配置说明

### 后端环境变量

后端通过 `AUTODEMAND_` 前缀读取配置。

常用变量：

| 变量 | 说明 | 默认值 |
| --- | --- | --- |
| `AUTODEMAND_DATA_DIR` | 应用数据目录 | 系统用户数据目录下的 `AutoDemand` |
| `AUTODEMAND_DATABASE_URL` | 数据库连接串 | `sqlite:///{data_dir}/autodemand.db` |
| `AUTODEMAND_DEFAULT_PROJECTS_ROOT` | 默认项目根目录 | `~/AutoDemandProjects` |
| `AUTODEMAND_COMMAND_TIMEOUT_SECONDS` | 命令执行超时 | `300` |
| `AUTODEMAND_MAX_COMMAND_OUTPUT` | 命令输出保留上限 | `100000` |
| `AUTODEMAND_RUN_MIGRATIONS` | 启动时是否自动迁移 | `true` |

可在根目录创建 `.env`：

```env
AUTODEMAND_DATA_DIR=/path/to/autodemand-data
AUTODEMAND_DEFAULT_PROJECTS_ROOT=/path/to/projects
```

### 模型配置

模型供应商不是通过环境变量直接配置，而是运行后在前端设置页中保存到数据库。

关键项：

- `base_url`
- `model_name`
- `api_key`
- `context_window_tokens`
- `output_reserve_tokens`

`api_key` 会进入 keyring；如果当前环境不支持 keyring，前端会提示。

## 数据与状态文件

### 本地数据库

默认数据库位于：

```text
{data_dir}/autodemand.db
```

### 开发脚本运行状态

后台启动脚本会写入：

- `.autodemand/dev.pid`
- `.autodemand/logs/api.log`
- `.autodemand/logs/web.log`

### 项目文档与产物

仓库根目录内的产物通常包括：

- `README.md`
- `doc/`
- 由项目动作或初始化任务生成的其他工程文件

## 开发流程建议

### 理解新功能前

建议先看：

1. `doc/01-system-overview.md`
2. `doc/02-architecture.md`
3. `apps/api/app/models.py`
4. 目标功能对应的 `routers/` 与 `services/`

### 修改后端时

建议步骤：

1. 先改 `services/` 业务逻辑。
2. 再改 `routers/` 暴露接口。
3. 如涉及接口数据结构，更新 `schemas.py`。
4. 如涉及持久化字段，更新 `models.py` 和 Alembic 迁移。
5. 补后端测试。
6. 如前端消费该字段，更新前端 `types.ts` 和 `api.ts`。

### 修改前端时

建议步骤：

1. 先看 `types.ts` 是否已有合适类型。
2. 在 `api.ts` 中统一接入新接口。
3. 使用 Query 管理服务端状态。
4. 只把 UI 选择状态放进 Zustand。
5. 补至少一个相关测试或验证路径。

## 数据库迁移

迁移文件位于：

- `apps/api/alembic/versions/`

如果新增模型字段或表，应同步新增 Alembic migration。当前仓库里迁移数量较多，说明模型仍在快速演进阶段，迁移兼容性是重要维护点。

## 运行与排障

## 常见问题 1：前端打不开或接口报错

排查顺序：

1. 检查 `pnpm dev` 或 `pnpm start:dev` 是否启动成功。
2. 访问 `http://127.0.0.1:8000/api/health`。
3. 查看 `.autodemand/logs/api.log` 和 `.autodemand/logs/web.log`。
4. 检查 5173 / 8000 端口是否被占用。

## 常见问题 2：仓库分析停在等待模型

可能原因：

- 没有配置 provider
- API Key 无效
- provider 返回错误

处理方式：

1. 进入设置页配置 provider。
2. 检查 `providers` 接口中的 `last_error`。
3. 重新执行分析 `retry` 或 `resume`。

## 常见问题 3：实现任务卡在等待审批

说明计划中存在高风险命令。

处理方式：

1. 在执行面板查看待审批命令。
2. 逐条批准或拒绝。
3. 如适合自动审核，可开启 `auto-command-review`。

## 常见问题 4：应用重启后任务状态异常

系统会在启动时尝试恢复和标记中断，但如果需要确认：

1. 查看 `jobs` 列表。
2. 查看 `implementation-workbench` 或 `project-actions`。
3. 对中断任务执行 retry。

AutoDemand 的设计本身假设“重启后任务应恢复为可重试，而不是继续假装运行”。

## 常见问题 5：runtime 无法启动

优先检查：

1. 启动命令是否为单进程。
2. `working_directory` 是否位于项目目录内。
3. 目标命令在当前环境中是否存在。

当前 runtime 命令不允许使用复杂的多进程编排方式作为单条启动命令。

## Git 与工作区维护

项目对 Git 的依赖比较强，主要体现在：

- 新项目初始化时会建立 Git 分支。
- 实现与项目动作依赖 worktree 隔离。
- `git_workspace` 项目动作会清理工作区并自动提交。

维护建议：

- 在真实项目目录中使用时，尽量保持 Git 可用。
- 避免在未提交的重要更改上直接做高风险自动化动作。
- 如工作区异常脏，优先查看 `GET /projects/{project_id}/git/status` 的结果。

## 日志与观测

当前项目没有独立的日志平台，观测主要来自：

- Job 列表
- Implementation / Project Action workbench
- Runtime 日志
- 开发脚本写入的 API 与 Web 日志

如果后续需要更强的线上观测能力，建议增加：

- 结构化日志
- trace id
- 后台任务耗时统计
- 失败分类指标

## 质量保障现状

当前仓库已经有：

- 后端 pytest
- 前端 vitest
- 前端 eslint
- 后端 ruff

但从代码形态看，更复杂的风险仍集中在：

- 长任务状态恢复
- worktree 集成失败
- 设计与实现版本切换
- 命令审批与自动审核

这些部分建议在每次大改后做一次端到端手动验证。

## 对维护者的建议

1. 任何涉及状态机变更的修改，都先梳理 `JobStatus`、`DesignStatus` 和前端展示逻辑。
2. 任何涉及文件写入的能力，都要确认路径越界保护与 worktree 隔离仍有效。
3. 任何涉及新任务类型的能力，都要补充：
   - 数据模型
   - 恢复逻辑
   - 事件刷新
   - 前端展示
4. 大型功能完成后，同步更新 `doc/`，不要只更新根 `README.md`。
