# Nexus

Nexus 是个人 AI 基础设施的控制平面。第 0 阶段提供本地控制台、FastAPI 服务和 SQLite 迁移。控制台通过实际 API 请求显示数据库就绪状态。

## 使用 Docker Compose

需要 Docker Engine 及支持 `up --wait` 的 Docker Compose v2 或更新版本。在仓库根目录运行：

```sh
docker compose config --quiet
docker compose up --build --wait --wait-timeout 90
curl -fsS http://127.0.0.1:5173/api/v1/health
```

打开 [控制台](http://127.0.0.1:5173) 或 [交互式 API 文档](http://127.0.0.1:8000/docs)。预期健康响应为 `{"status":"ok","database":"ready"}`。API 容器会在启动前运行迁移，SQLite 文件写入 `nexus-data` 命名卷。

用 `docker compose logs api web` 查看启动日志，用 `docker compose down` 停止容器并保留数据库。如果本机端口已被占用，将 `.env.example` 复制为 `.env` 并修改端口，访问时使用对应的新端口。

## 原生开发

需要 Python 3.12 或更新版本、uv 0.11.6 和 Node.js 24。工具链版本记录在 `.python-version` 与 `.node-version`。

在仓库根目录启动 API：

```sh
uv sync --locked --directory apps/server
uv run --locked --directory apps/server alembic upgrade head
uv run --locked --directory apps/server uvicorn nexus_server.main:app --reload --host 127.0.0.1 --no-proxy-headers
```

在另一个终端从仓库根目录启动控制台：

```sh
npm ci
npm run dev
```

原生 SQLite 文件默认为 `apps/server/nexus.db`。如需使用其他 SQLite 文件，请在运行迁移和 API 的进程环境里设置同一个 `NEXUS_DATABASE_URL`。使用非默认 API 地址时，为 Vite 进程设置 `NEXUS_API_TARGET`，例如 `http://127.0.0.1:18000`。

## 验证与开发

```sh
uv run --locked --directory apps/server ruff check . ../../tests
uv run --locked --directory apps/server ruff format --check . ../../tests
uv run --locked --directory apps/server pytest
npm run lint
npm run format:check
npm run build
npx playwright install chromium
npm run test:e2e
```

Playwright 会在 15173 和 18000 端口启动独立服务，并对临时数据库执行迁移，测试结束时随服务停止。修改后端 API 模型后，用 `npm run contracts:generate` 更新 OpenAPI 和 TypeScript 类型。

- [架构决策](docs/architecture/0001-control-plane.md)
- [安全模型](docs/security/foundation.md)
- [第三方集成入口](docs/architecture/integration-survey.md)
- [路线图](ROADMAP.md)

当前仓库采用规划书中的暂定 Apache-2.0 许可。 [许可证](LICENSE)
