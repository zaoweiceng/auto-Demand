# AutoDemand

## 中文说明

AutoDemand 是一个本地优先的 AI 需求设计与实现工作台。它帮助你把一个项目想法或需求说明，逐步拆解为可审阅的架构层级、共享契约、组件实现计划和可执行任务，并在本地项目目录中完成受控实现。

它的目标不是只生成一次性的代码片段，而是提供一条更完整的工程流程：

1. 录入项目目标与需求。
2. 生成并迭代项目架构、设计层级和子组件。
3. 审阅并确认每个设计范围。
4. 维护共享能力、接口、类型、变量和项目契约。
5. 为已确认的组件生成实现计划。
6. 在隔离 worktree 中写入文件、执行验证命令、记录执行过程。
7. 遇到边界、契约、命令或验证失败时，提供重试、修复或升级方案。

## 主要功能

- 项目设计工作台：从项目目标生成架构树，并支持逐层细化、编辑、确认和版本追踪。
- 递归设计与实现：支持对子树递归生成实现计划，并自动处理任务依赖与串行执行顺序。
- 共享契约管理：将接口、类型、变量、函数、外部服务等作为共享能力记录，供调用方和实现方共同遵守。
- 本地仓库分析：扫描现有项目结构，提取技术栈、文件事实、符号和潜在能力。
- 安全实现流程：实现任务在隔离 Git worktree 中执行，成功后再集成回项目。
- 命令审批与执行记录：验证命令逐条审核、逐条执行，并在执行面板展示命令、输出、退出码和失败原因。
- 失败恢复：针对边界冲突、契约缺失、命令失败、验证失败等情况提供重试、定向修复、契约任务或项目级任务升级。
- 本地优先：默认使用本机 SQLite 数据库和本地项目目录；模型供应商配置与 API Key 由本地设置保存。

## 技术栈

### 后端

- Python 3.12+
- FastAPI
- SQLAlchemy
- Alembic
- Pydantic
- uv

### 前端

- React 19
- TypeScript
- Vite
- Ant Design
- TanStack Query
- React Flow
- Zustand
- Vitest

## 项目结构

```text
.
├── apps
│   ├── api                 # FastAPI 后端、数据库模型、任务调度和 AI 工作流
│   │   ├── app
│   │   │   ├── routers      # API 路由
│   │   │   ├── services     # 设计、实现、契约、仓库分析、执行等核心服务
│   │   │   └── models.py    # SQLAlchemy 模型
│   │   ├── alembic          # 数据库迁移
│   │   └── tests            # 后端测试
│   └── web                 # React 前端
│       └── src
│           ├── components   # 设计画布、属性面板、执行面板、任务队列等
│           ├── utils        # 布局、执行状态、树结构工具
│           └── api.ts       # 前端 API 客户端
├── scripts                 # 本地开发启动/停止脚本
├── package.json            # 根工作区脚本
├── pnpm-workspace.yaml
└── README.md
```

## 环境要求

- Node.js 20+
- pnpm
- Python 3.12+
- uv
- Git

macOS 上如果使用一键脚本，还需要系统中可用 `lsof`，用于检测端口占用。

## 快速开始

安装依赖并启动前后端：

```bash
pnpm install
uv sync --project apps/api --dev
uv run --project apps/api alembic -c apps/api/alembic.ini upgrade head
pnpm dev
```

默认地址：

- Web: http://127.0.0.1:5173
- API: http://127.0.0.1:8000
- API Docs: http://127.0.0.1:8000/docs

也可以使用本地脚本：

```bash
pnpm start:dev
```

停止脚本启动的服务：

```bash
pnpm stop:dev
```

脚本会把 PID 和日志写入 `.autodemand/` 目录。

## 模型供应商配置

启动应用后，进入前端设置面板配置 OpenAI-compatible 模型供应商：

- Base URL，例如 `https://api.openai.com/v1`
- Model Name
- API Key
- Context Window Tokens
- Output Reserve Tokens

API Key 会通过系统 keyring 保存；如果当前环境不支持 keyring，应用会在设置面板中提示。

## 常用命令

```bash
# 同时启动 API 和 Web
pnpm dev

# 前台启动 API
pnpm start:api

# 前台启动 Web
pnpm start:web

# 后台启动开发服务
pnpm start:dev

# 停止后台开发服务
pnpm stop:dev

# 构建前端
pnpm build

# 运行全部测试
pnpm test

# 运行 lint
pnpm lint
```

也可以分别运行：

```bash
# 后端测试
uv run --project apps/api pytest

# 前端测试
pnpm --dir apps/web test

# 前端类型检查与构建
pnpm --dir apps/web build
```

## 配置项

后端使用 `AUTODEMAND_` 前缀读取环境变量。常用配置包括：

| 环境变量 | 说明 | 默认值 |
| --- | --- | --- |
| `AUTODEMAND_DATA_DIR` | 应用数据目录 | 系统用户数据目录下的 `AutoDemand` |
| `AUTODEMAND_DATABASE_URL` | 数据库连接 | `sqlite:///{data_dir}/autodemand.db` |
| `AUTODEMAND_DEFAULT_PROJECTS_ROOT` | 默认项目创建目录 | `~/AutoDemandProjects` |
| `AUTODEMAND_COMMAND_TIMEOUT_SECONDS` | 命令执行超时时间 | `300` |
| `AUTODEMAND_MAX_COMMAND_OUTPUT` | 最大命令输出保留长度 | `100000` |
| `AUTODEMAND_RUN_MIGRATIONS` | 启动时是否运行迁移 | `true` |

可以在仓库根目录创建 `.env` 文件：

```env
AUTODEMAND_DATA_DIR=/path/to/autodemand-data
AUTODEMAND_DEFAULT_PROJECTS_ROOT=/path/to/projects
```

## 基本使用流程

1. 打开 Web 页面。
2. 在设置中配置模型供应商。
3. 创建新项目，填写项目名称、目标和描述。
4. 让 AutoDemand 生成初始设计。
5. 在设计画布中查看架构层级，并对需要的节点继续细化。
6. 确认设计层级。
7. 对确认后的组件生成实现预览。
8. 审阅实现计划，包括文件变更、契约变更、验证命令和依赖关系。
9. 确认实施。
10. 在执行面板查看文件写入、命令审批、验证输出和失败修复方案。

## 安全与边界设计

AutoDemand 在实现阶段会尽量降低对用户项目的直接风险：

- 使用隔离 Git worktree 执行实现和验证。
- 先生成计划，用户确认后才执行。
- 组件任务只能修改其拥有的路径。
- 公共类型、接口、Schema、配置等需要作为契约变更声明。
- 高风险命令需要审批或自动审核。
- 命令输出、退出码、失败原因会记录到执行面板。
- 应用重启或任务中断后会保留可恢复状态。

需要注意的是，AutoDemand 会在用户授权后修改本地项目文件并执行本地命令。请只在你信任的项目目录中使用，并在重要项目上保持 Git 工作区可回滚。

## 开发说明

后端代码位于 `apps/api`，前端代码位于 `apps/web`。根目录通过 pnpm workspace 管理前端包，通过 uv 管理 Python 后端。

数据库迁移：

```bash
uv run --project apps/api alembic -c apps/api/alembic.ini upgrade head
```

创建新的迁移时，请在 `apps/api/alembic/versions` 下添加 Alembic revision。

## 贡献

欢迎提交 issue、建议和 pull request。建议在提交前运行：

```bash
git diff --check
pnpm test
pnpm lint
```

如果你的改动涉及任务调度、文件写入、命令执行、共享契约或递归实现流程，请同时补充后端测试和前端状态展示测试。

## 许可证

本项目基于 MIT License 开源。详见 [LICENSE](LICENSE)。

---

## English

AutoDemand is a local-first, AI-assisted product design and implementation workspace. It helps you turn a product idea or project brief into reviewable architecture, shared contracts, component implementation plans, and executable local tasks.

AutoDemand is designed for an engineering workflow rather than one-shot code generation:

1. Capture the project goal and requirements.
2. Generate and refine architecture scopes and component trees.
3. Review and approve each design scope.
4. Maintain shared capabilities, interfaces, types, variables, and project contracts.
5. Generate implementation plans for approved components.
6. Write files, run validation commands, and record execution details in isolated worktrees.
7. Recover from boundary conflicts, contract issues, command failures, and validation errors with retry, repair, or escalation paths.

## Features

- Design workbench: generate, refine, edit, approve, and version project architecture.
- Recursive planning and implementation: preview implementation plans for a design subtree and coordinate task dependencies.
- Shared contract management: model interfaces, types, variables, functions, and external services as reusable design contracts.
- Local repository analysis: scan project files, infer technology context, collect symbols, and identify candidate capabilities.
- Safer implementation flow: execute implementation tasks in isolated Git worktrees before integrating changes.
- Command approval and execution history: review, approve, run, and inspect validation commands with output and exit codes.
- Failure recovery: retry scoped plans, request directed repairs, upgrade to contract tasks, or escalate to project-level tasks.
- Local-first storage: use local SQLite and local project directories by default; model providers and API keys are configured locally.

## Tech Stack

### Backend

- Python 3.12+
- FastAPI
- SQLAlchemy
- Alembic
- Pydantic
- uv

### Frontend

- React 19
- TypeScript
- Vite
- Ant Design
- TanStack Query
- React Flow
- Zustand
- Vitest

## Repository Layout

```text
.
├── apps
│   ├── api                 # FastAPI backend, database models, schedulers, AI workflows
│   │   ├── app
│   │   │   ├── routers      # API routes
│   │   │   ├── services     # Design, implementation, contracts, analysis, execution
│   │   │   └── models.py    # SQLAlchemy models
│   │   ├── alembic          # Database migrations
│   │   └── tests            # Backend tests
│   └── web                 # React frontend
│       └── src
│           ├── components   # Canvas, inspector, execution panel, queue panel
│           ├── utils        # Layout, execution state, tree helpers
│           └── api.ts       # Frontend API client
├── scripts                 # Local development scripts
├── package.json            # Root workspace scripts
├── pnpm-workspace.yaml
└── README.md
```

## Requirements

- Node.js 20+
- pnpm
- Python 3.12+
- uv
- Git

On macOS, the one-click development scripts also expect `lsof` to be available for port checks.

## Quick Start

Install dependencies and start both backend and frontend:

```bash
pnpm install
uv sync --project apps/api --dev
uv run --project apps/api alembic -c apps/api/alembic.ini upgrade head
pnpm dev
```

Default URLs:

- Web: http://127.0.0.1:5173
- API: http://127.0.0.1:8000
- API Docs: http://127.0.0.1:8000/docs

You can also use the local scripts:

```bash
pnpm start:dev
```

Stop the script-managed services:

```bash
pnpm stop:dev
```

The scripts write PIDs and logs under `.autodemand/`.

## Model Provider Setup

After starting the app, open the web UI and configure an OpenAI-compatible provider in Settings:

- Base URL, for example `https://api.openai.com/v1`
- Model Name
- API Key
- Context Window Tokens
- Output Reserve Tokens

API keys are stored through the system keyring when available. If keyring support is unavailable, the settings panel will show a warning.

## Common Commands

```bash
# Start API and Web together
pnpm dev

# Start API in the foreground
pnpm start:api

# Start Web in the foreground
pnpm start:web

# Start development services in the background
pnpm start:dev

# Stop background development services
pnpm stop:dev

# Build the frontend
pnpm build

# Run all tests
pnpm test

# Run lint checks
pnpm lint
```

Run each side separately:

```bash
# Backend tests
uv run --project apps/api pytest

# Frontend tests
pnpm --dir apps/web test

# Frontend type check and build
pnpm --dir apps/web build
```

## Configuration

The backend reads environment variables with the `AUTODEMAND_` prefix.

| Variable | Description | Default |
| --- | --- | --- |
| `AUTODEMAND_DATA_DIR` | Application data directory | Platform user data directory for `AutoDemand` |
| `AUTODEMAND_DATABASE_URL` | Database URL | `sqlite:///{data_dir}/autodemand.db` |
| `AUTODEMAND_DEFAULT_PROJECTS_ROOT` | Default project creation root | `~/AutoDemandProjects` |
| `AUTODEMAND_COMMAND_TIMEOUT_SECONDS` | Command timeout in seconds | `300` |
| `AUTODEMAND_MAX_COMMAND_OUTPUT` | Maximum stored command output length | `100000` |
| `AUTODEMAND_RUN_MIGRATIONS` | Run migrations on startup | `true` |

You can create a `.env` file in the repository root:

```env
AUTODEMAND_DATA_DIR=/path/to/autodemand-data
AUTODEMAND_DEFAULT_PROJECTS_ROOT=/path/to/projects
```

## Basic Workflow

1. Open the web UI.
2. Configure a model provider in Settings.
3. Create a project with a name, goal, and description.
4. Let AutoDemand generate the initial design.
5. Inspect the architecture in the design canvas and expand nodes as needed.
6. Approve design scopes.
7. Generate an implementation preview for an approved component.
8. Review file changes, contract changes, validation commands, and dependencies.
9. Confirm implementation.
10. Use the execution panel to inspect file writes, command approvals, validation output, and repair options.

## Safety Model

AutoDemand tries to keep implementation changes controlled and recoverable:

- Implementation runs happen in isolated Git worktrees.
- Plans are generated first and executed only after user confirmation.
- Component tasks are restricted to owned paths.
- Shared types, interfaces, schemas, config, and workspace changes are treated as contract changes.
- High-risk commands require approval or automatic review.
- Command output, exit codes, and failure reasons are recorded in the execution panel.
- Interrupted tasks can be recovered or retried.

AutoDemand can modify local project files and execute local commands after approval. Use it only with project directories you trust, and keep important work under Git so changes remain reviewable and reversible.

## Development Notes

Backend code lives in `apps/api`; frontend code lives in `apps/web`. The repository uses pnpm workspaces for JavaScript packages and uv for the Python backend.

Run database migrations:

```bash
uv run --project apps/api alembic -c apps/api/alembic.ini upgrade head
```

New database migrations should be added under `apps/api/alembic/versions`.

## Contributing

Issues, ideas, and pull requests are welcome. Before submitting changes, consider running:

```bash
git diff --check
pnpm test
pnpm lint
```

If your change touches scheduling, file writes, command execution, shared contracts, or recursive implementation flows, please include focused backend tests and frontend state coverage.

## License

This project is released under the MIT License. See [LICENSE](LICENSE).
