# ADR 0001 · 单体控制平面与集成边界

## 背景

Nexus 需要在个人设备上运行统一的管理界面，并为第三方应用和远程节点提供清晰的集成边界。第 0 阶段优先验证从浏览器到 API 和数据库的完整调用链。

## 决策

用 Monorepo 管理 React 控制台和 FastAPI 控制平面。采用同源 `/api/v1`，开发期间由 Vite 将 API 请求转发给 FastAPI。FastAPI 的 Pydantic 模型生成 OpenAPI，前端直接使用从 OpenAPI 生成的 TypeScript 类型。

```mermaid
flowchart LR
    Browser[浏览器] --> Web[React 控制台与 Vite 开发代理]
    Web -->|/api/v1| API[FastAPI 控制平面]
    API --> SQL[(SQLite)]
    Alembic[Alembic] -->|应用版本迁移| SQL
```

| 目录                                    | 职责                                     |
| --------------------------------------- | ---------------------------------------- |
| `apps/web`                              | React 控制台与开发代理                   |
| `apps/server`                           | FastAPI、配置、数据库模型与 Alembic 迁移 |
| `apps/agent`                            | 远程节点 Agent 的目录边界                |
| `apps/server/src/nexus_server/adapters` | 第三方适配器及其能力声明                 |
| `catalog/templates`                     | 应用部署模板                             |
| `packages/contracts`                    | 生成的 OpenAPI 和前端类型                |
| `infrastructure`                        | Docker 构建与后续代理配置                |
| `tests`                                 | 单元、集成、端到端验证                   |

SQLite 让单实例的启动与持久化只依赖一个数据库文件。用 SQLAlchemy 和 Alembic 管理模型和演进，后续切换到 PostgreSQL 时需要增加驱动、迁移数据并覆盖兼容性测试。Compose 启动单个 API 进程，在接受请求前完成迁移。

Adapter 负责第三方特定行为，按能力声明暴露可用操作。后续引入 Go Agent 后，由 Agent 在节点侧执行授权操作，控制平面负责任务状态和权限。实际平台和运行方式见 [集成入口](integration-survey.md)。

## API 数据规范

API 使用 JSON。成功响应返回资源本身或操作结果。已定义的 API 错误返回 `{"error":{"code":"…","message":"…"}}`，调用方使用 `code` 分支。健康接口成功时返回 `status=ok` 和 `database=ready`，数据库不可访问或初始表缺失时返回 HTTP 503 和 `database_unavailable`。

JSON 契约变更从后端模型发起。健康检查读取当前控制平面依赖的表。第 1 阶段的运行设计见 [单机应用管理](0002-local-console.md)，权限边界见 [安全模型](../security/foundation.md)。 [FastAPI 路由](https://fastapi.tiangolo.com/tutorial/bigger-applications/) · [Alembic 迁移](https://alembic.sqlalchemy.org/en/latest/tutorial.html) · [Compose 启动顺序](https://docs.docker.com/compose/how-tos/startup-order/)
