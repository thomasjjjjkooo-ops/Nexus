# Nexus

Nexus 是个人 AI 基础设施的控制平面。单机控制台提供本地管理员登录、系统资源监控、应用注册与健康检查、Docker 生命周期和日志，以及操作审计。

## 使用 Docker Compose

需要运行中的 Docker Engine 及支持 `up --wait` 的 Docker Compose v2 或更新版本。在仓库根目录构建并初始化本地管理员。

```sh
docker compose config --quiet
docker compose up --build --wait --wait-timeout 90
docker compose exec api python -m nexus_server.admin admin
```

初始化命令会交互式要求输入并确认至少 12 个字符的密码。打开控制台并用刚建立的账号登录。API 容器会在启动前运行迁移，SQLite 文件写入 `nexus-data` 命名卷。 [控制台](http://127.0.0.1:5173) · [交互式 API 文档](http://127.0.0.1:8000/docs)

用 `docker compose logs api web` 查看启动日志，用 `docker compose down` 停止容器并保留数据库。如果本机端口已被占用，将 `.env.example` 复制为 `.env` 并修改端口，访问时使用对应的新端口。

macOS 上如果终端找不到 Docker Desktop 的 CLI，可先运行 `export PATH="/Applications/Docker.app/Contents/Resources/bin:$PATH"`。

### 启用 Docker 管理

使用额外的 Compose 文件给 API 进程授予访问本地 Docker Unix socket 的权限。

```sh
docker compose -f compose.yaml -f compose.docker.yaml up --build --wait --wait-timeout 90
```

Docker Desktop 使用默认的挂载路径与组。Linux 上如果 socket 的路径或数字组 ID 不同，通过 `.env` 设置 `NEXUS_DOCKER_SOCKET_PATH` 和 `NEXUS_DOCKER_GID`。Docker 适配器的候选列表只包含带 `io.nexus.managed=true` 的容器，注册后以完整容器 ID 授权，容器替换后需要更新注册。

将标签加在您希望交由 Nexus 管理的容器上，例如为该容器的 Compose 服务写入 `labels: ["io.nexus.managed=true"]`。在控制台的 **应用** 中选择 **注册应用**，选中 Docker 容器并填写浏览器可访问的原生界面网址。生命周期按钮根据真实容器状态和能力显示。 [Docker socket 安全边界](docs/security/foundation.md)

### 注册外部服务

选择 **外部服务**，填写名称和原生界面网址。若需要健康检查，把 API 进程可直接访问的完整探测网址加入 `NEXUS_HEALTH_TARGETS`，例如 `http://host.docker.internal:8080/health`。多个网址用逗号分隔。更新 Compose 环境后重新执行启动命令，再在应用表单填入相同的探测网址。仅填写原生界面网址时，应用仍可从控制台打开，健康状态显示为未知。

## 原生开发

需要 Python 3.12 或更新版本、uv 0.11.6 和 Node.js 24。工具链版本记录在 `.python-version` 与 `.node-version`。

在仓库根目录启动 API：

```sh
uv sync --locked --directory apps/server
uv run --locked --directory apps/server alembic upgrade head
uv run --locked --directory apps/server python -m nexus_server.admin admin
uv run --locked --directory apps/server uvicorn nexus_server.main:app --reload --host 127.0.0.1 --no-proxy-headers
```

在另一个终端从仓库根目录启动控制台：

```sh
npm ci
npm run dev
```

原生 SQLite 文件默认为 `apps/server/nexus.db`。如需使用其他 SQLite 文件，请在运行迁移和 API 的进程环境里设置同一个 `NEXUS_DATABASE_URL`。使用非默认 API 地址时，为 Vite 进程设置 `NEXUS_API_TARGET`，例如 `http://127.0.0.1:18000`。

原生开发时通过环境变量设置 `NEXUS_HEALTH_TARGETS`。如需管理 Docker，也可设置 `NEXUS_DOCKER_SOCKET` 为本地 Unix socket 的绝对路径。Docker Desktop 常见路径为 `$HOME/.docker/run/docker.sock`，可用 `docker context inspect desktop-linux` 核对。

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

Playwright 在 15173、18000 和 18001 端口运行独立 Web、API 和测试 HTTP 服务，并使用临时数据库。运行 `python3 tests/integration/smoke_compose.py` 可在当前 Docker context 下执行完整容器验收。该脚本创建和清理独立测试项目及测试容器。在 Linux 上使用非默认 Docker socket 组时，先按上文设置环境变量。

修改后端 API 模型后，用 `npm run contracts:generate` 更新 OpenAPI 和 TypeScript 类型。

- [架构决策](docs/architecture/0001-control-plane.md)
- [安全模型](docs/security/foundation.md)
- [第三方集成入口](docs/architecture/integration-survey.md)
- [路线图](ROADMAP.md)

当前仓库采用规划书中的暂定 Apache-2.0 许可。 [许可证](LICENSE)
