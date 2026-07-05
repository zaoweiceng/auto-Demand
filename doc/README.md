# AutoDemand 项目文档

本文档目录用于说明 AutoDemand 的产品定位、系统架构、核心数据模型、接口设计、开发方式以及运维排障方法。内容以当前仓库实现为准，适合作为新成员入门、功能排查和后续迭代的基础材料。

## 文档导航

- [01-system-overview.md](./01-system-overview.md)：项目目标、核心能力、系统边界和主要使用流程。
- [02-architecture.md](./02-architecture.md)：整体架构、模块分层、事件机制、关键工作流和安全设计。
- [03-backend.md](./03-backend.md)：FastAPI 后端结构、服务职责、后台任务机制和关键实现细节。
- [04-frontend.md](./04-frontend.md)：React 前端结构、状态流、界面组成和交互方式。
- [05-data-model.md](./05-data-model.md)：核心数据库实体、状态机与实体关系说明。
- [06-api.md](./06-api.md)：主要 REST API 与 WebSocket 事件总览。
- [07-development-and-operations.md](./07-development-and-operations.md)：本地开发、测试、构建、配置、运行与排障。

## 适用对象

- 第一次接手本项目的开发者
- 需要理解 AutoDemand 工作流的产品或架构角色
- 需要定位实现队列、项目动作、仓库分析、运行时会话等问题的维护者
- 准备扩展 API、数据模型或前端工作台的贡献者

## 项目一句话说明

AutoDemand 是一个本地优先的 AI 需求设计与实现工作台。它将“项目目标 -> 设计层级 -> 共享契约 -> 实现计划 -> 隔离执行 -> 修复升级”串成一条可审阅、可恢复、可追踪的工程流程。

## 建议阅读顺序

1. 先读 [01-system-overview.md](./01-system-overview.md)，建立整体认知。
2. 再读 [02-architecture.md](./02-architecture.md) 和 [05-data-model.md](./05-data-model.md)，理解核心抽象。
3. 根据职责继续读 [03-backend.md](./03-backend.md) 或 [04-frontend.md](./04-frontend.md)。
4. 需要联调或排查接口时查阅 [06-api.md](./06-api.md)。
5. 需要运行、测试、发布或定位环境问题时查阅 [07-development-and-operations.md](./07-development-and-operations.md)。

## 文档约束

- 本文档描述的是当前仓库实现，不假设尚未落地的规划。
- 如代码与文档出现冲突，应以代码为准，并同步更新对应文档。
- 若新增大型模块、状态流或后台任务，建议同步更新本目录，而不是只修改根目录 `README.md`。
