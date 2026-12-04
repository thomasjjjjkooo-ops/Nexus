# Nexus

Nexus 是个人 AI 基础设施的控制平面，提供本机与远程节点监控、应用目录、容器管理、共享模型网关、GPU 任务调度及网络入站和出站管理。

## 生产部署

Nexus 1.0 提供 HTTPS 控制台、OIDC、四种角色、文件注入密钥和加密备份。 [上线、升级与恢复指南](docs/deployment/production.md)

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

### 从应用目录部署

1. 使用 `compose.docker.yaml` 启用 Docker 管理，在控制台打开 **应用目录**。可以先选择轻量的 **Caddy** 模板。
2. 选择固定版本，填写宿主机端口和模板提供的环境变量选项。点击 **检查并预览**，核对镜像大小、资源、数据卷、端口冲突和生成的 Compose YAML。
3. 点击 **部署** 后，Nexus 才会拉取镜像和创建容器。在 **部署** 页面查看进度、实际失败原因、当前版本和持久卷。服务就绪后会加入 **应用**。
4. 在 **部署** 页面可以切换到另一个固定版本。更新会短暂停机，复制数据卷后启动并检查候选版本。启动失败时，Nexus 用原镜像和原卷恢复旧服务。成功更新后，旧数据卷仍保留供恢复使用。
5. 移除时可以保留数据并稍后恢复，也可以输入应用名称确认永久删除该部署拥有的数据卷。

默认只发布本地回环端口。模板没有模型、供应商凭据或应用账户的自动配置。各应用的初始化方式见目录条目中的上游文档。ComfyUI 当前使用注明发布方的 CPU 镜像，该镜像只提供 Linux amd64 架构。 [目录模板规范](catalog/README.md)

### 启用 AI 服务

组合 `compose.ai.yaml` 和 `compose.ai-clients.yaml` 可启动 LiteLLM、ComfyUI、SillyTavern、Open WebUI 与 code-server。在 **模型网关** 配置供应商、注册模型、生成应用密钥和查看用量。在 **工作流** 提交 ComfyUI API 格式工作流、查看实时节点状态和获取图片。 [AI 服务部署与 Docker Desktop 验收](docs/deployment/ai-services.md)

### 启用网络管理

组合 `compose.network.yaml` 与 Docker 管理配置，使用 **网络规则** 创建 Caddy 域名和访问控制规则、检查 TLS 状态，或管理应用的 Mihomo 与 sing-box 出站。 [部署和验收指南](docs/deployment/network-management.md)

### 启用跨设备节点

组合 `compose.nodes.yaml` 启动专用 HTTPS 网关。通过 **节点** 页面签发邀请码、查看 Linux、Windows 和 macOS Agent 的心跳和资源指标，并管理节点明确授权的 Docker 容器。 [部署与复验指南](docs/deployment/distributed-nodes.md)

### 启用 GPU 资源与任务队列

在 **GPU 与任务** 中查看节点上报的 GPU，为 llama.cpp 与 ComfyUI 配置执行器并提交优先级任务。调度器记录资源分配、工作流结果与模型驻留状态。 [GPU 部署与复验指南](docs/deployment/gpu-compute.md)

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

Playwright 在 15173、18000 和 18001 端口运行独立 Web、API 和测试 HTTP 服务，并使用临时数据库。在当前 Docker context 下运行 `python3 tests/integration/smoke_compose.py` 验证容器管理，运行 `python3 tests/integration/smoke_catalog.py` 验证目录部署、更新失败恢复和数据选择。脚本创建并清理独立测试项目。

修改后端 API 模型后，用 `npm run contracts:generate` 更新 OpenAPI 和 TypeScript 类型。

- [架构决策](docs/architecture/0001-control-plane.md)
- [安全模型](docs/security/foundation.md)
- [第三方集成入口](docs/architecture/integration-survey.md)
- [路线图](ROADMAP.md)

当前仓库采用规划书中的暂定 Apache-2.0 许可。 [许可证](LICENSE)
