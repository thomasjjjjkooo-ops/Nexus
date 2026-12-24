<p align="center">
  <img src="docs/assets/nexus-logo.png" alt="Nexus 图标" width="128" height="128" />
</p>

<h1 align="center">Nexus</h1>

<p align="center">
  <strong>模块化个人 AI 基础设施控制平面</strong>
</p>

<p align="center">
  <a href="README.md">English</a> · <strong>简体中文</strong>
</p>

<p align="center">
  <a href="https://github.com/thomasjjjjkooo-ops/Nexus/actions/workflows/ci.yml"><img src="https://github.com/thomasjjjjkooo-ops/Nexus/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
  <a href="https://github.com/thomasjjjjkooo-ops/Nexus/releases/latest"><img src="https://img.shields.io/github/v/release/thomasjjjjkooo-ops/Nexus" alt="Release" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-blue.svg" alt="License: Apache-2.0" /></a>
  <img src="https://img.shields.io/badge/python-3.12%2B-3776ab.svg" alt="Python 3.12+" />
  <img src="https://img.shields.io/badge/go-agent-00add8.svg" alt="Go Agent" />
  <img src="https://img.shields.io/badge/react-19%20%2B%20vite-61dafb.svg" alt="React 19 + Vite" />
</p>

Nexus 是开源、本地优先（Local-first）的个人 AI 基础设施控制平面。通过统一的 Web 控制台与 OpenAPI 控制接口，协同管理本机与远程节点、Docker 容器、固定版本应用目录、统一 AI 模型网关、ComfyUI 工作流、GPU 任务调度以及安全的网络入站与出站策略。

**SillyTavern 同步**可通过私网双向同步各设备的角色卡、聊天、世界书和预设，并在 Nexus 配对及查看中枢同步状态。 [部署与配对](docs/deployment/sillytavern-sync.md)

**OpenList / AList 全链路优化**涵盖多形态锁定镜像模板（`lite`/`ffmpeg`/`aria2`/`aio`）、密码库 `OPENLIST_ADMIN_PASSWORD` 注入与受控改密、白名单宿主机目录挂载（`NEXUS_STORAGE_BIND_ROOTS`）、Mihomo 出站代理分流、Caddy 反代 WebDAV/直链免登录放行与流式透传、流式 WebDAV 加密备份（含自动建目录、连通性测试、远端浏览/拉回校验与同步清理），以及独立 `/openlist` 控制台（网盘挂载异常与恢复告警、离线/复制任务管理、多端 WebDAV 快捷配置、只读文件浏览与脱敏配置导出）。 [OpenList 集成指南](docs/deployment/openlist.md)

管理员可以在 **密码管理器** 中搜索、查看、复制和更新应用登录密码。本地开发设置持久的 `NEXUS_AI_ENCRYPTION_KEY`，生产环境使用部署的密钥文件。应用改密后，可在 Nexus 更新保存的记录。 [密钥文件、轮换与恢复](docs/deployment/production.md#密钥文件和轮换)

---

## 核心能力

| 模块                    | 主要功能                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| ----------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **控制平面与鉴权**      | FastAPI + SQLite（Alembic 可逆迁移）、React 19 + TypeScript 控制台（支持中英双语、浅色/深色主题、支持中英文与拼音模糊检索的全局 `Ctrl+K` / `Cmd+K` 命令面板与快捷操作、URL 路由以及内置预设/快捷变量/实时预览/安全模式 `?safe-css=1` 的 CSS 自定义界面）、Argon2id 本地账户、Web 端用户与活跃会话治理（支持强制下线与最后管理员保护）、RFC 6238 TOTP MFA（含一次性恢复码与密钥轮换）、OIDC Authorization Code + PKCE、四种 RBAC 角色（管理员 / 运维 / 开发 / 观察者）、多条件审计日志搜索与防公式注入 CSV/JSON 导出及 API 限流                                                                                                                                                                                                                                                                                                                                                                                                                                                           |
| **应用管理与目录**      | 外部服务健康探测（白名单校验、禁用重定向）、类 Uptime Kuma 可视化运行状态页（后台定时巡检、心跳状态条、24h/30d 可用率、响应延迟曲线与异常中断记录）、告警规则与通知中心（Webhook HMAC/Bearer、Telegram、Discord、飞书、钉钉、Bark、SMTP，支持目标白名单、冷却防风暴与节点维护期自动静默）、按标签授权的 Docker 容器生命周期、实时资源占用监控（CPU/内存/网络/PIDs）与 SSE 实时流式日志（关键词过滤高亮与 `.log` 导出）；内置 16 个锁定 `@sha256:` 摘要的应用模板（OpenList、ComfyUI、SillyTavern、code-server、Open WebUI、LiteLLM、Ollama、Caddy、Mihomo、sing-box、vLLM、n8n、Qdrant、Speaches、Kokoro TTS、SearXNG），支持经严格安全校验的自定义 YAML 模板导入与密码库 `secret:<id>` 凭据绑定（预览自动脱敏、启动时临时注入），支持 Compose 预览、端口/资源预检、数据卷副本升级与失败自动回滚                                                                                                                                                                                         |
| **AI 模型网关与工作流** | 集成 LiteLLM，支持服务商密钥加密存储与零停机原地轮换、统一 `/llm/v1` OpenAI 兼容入口、独立应用 Bearer 密钥（支持日/月 Token 配额与 USD 费用预算熔断）、模型失败自动回退链路、流式首 Token 延迟与 Token/费用趋势统计（不记录提示词与输出）；提供 LM Studio 高级控制台（原生 v1 / 旧版 v0 协议能力探测、参数化加载与按实例卸载、远程模型下载进度追踪、有状态原生推理与推理强度/MCP 插件测速工作台、一键同步模型到统一网关）与 Ollama 原生管理控制台（`/api/tags`、`/api/ps` 显存驻留查看、`keep_alive` 加载与卸载、远程模型拉取/删除与一键同步至统一网关）；支持 ComfyUI API 格式工作流参数表单自动提取与类型化提交、WebSocket 实时进度、作品画廊搜索过滤、灯箱大图预览与一键复现参数；支持多机本地模型资产清点（`/models`），安全只读扫描本机与远程节点白名单目录并统计磁盘分布与跨机重复副本；支持统一 MCP 网关（`/mcp`），基于 `NEXUS_MCP_TARGETS` 白名单注册与探测 Streamable HTTP / SSE MCP Server 工具目录，按应用签发隔离的 `nxm_` Bearer 令牌并通过 `/mcp/v1/{server_id}` 受控转发 |
| **网络入站与出站**      | 基于 Caddy 的域名/路径优先级反向代理、HTTP / 本地 CA / 公网 ACME TLS 状态检查、CIDR 访问控制、WebSocket 转发及一键 **通用应用登录网关**（`/__nexus_auth/*` 与 `/app-auth`：为 ComfyUI、Qdrant、SearXNG 等缺少原生登录界面的应用提供严格 CSP 的 Nexus 账号密码 + TOTP MFA 通用登录页、按应用角色白名单、隔离会话集中治理以及 Caddy/Nginx/Traefik 反代配置片段）；基于 Mihomo 与 sing-box 的代理节点、代理组与应用级 HTTP(S) 出站；支持脱敏配置差异、组件原生校验、应用后可达性探测与自动回滚                                                                                                                                                                                                                                                                                                                                                                                                                                                                                              |
| **分布式节点**          | 轻量跨平台 Go Agent（`linux/amd64`、`linux/arm64`、`darwin/arm64`、`windows/amd64`），主动经 HTTPS 连接独立节点网关；支持一次性邀请码、AES-256-GCM 加密的 Ed25519 节点身份、防重放签名心跳、Agent 版本落后与能力缺失提醒、资源监控、节点维护/暂停调度模式（优雅排空与可选取消任务/卸载模型）以及受控远程 Docker 启停、暂停/恢复与日志                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |
| **GPU 资源编排**        | 异构 GPU 遥测，覆盖 NVIDIA CUDA（含 MIG 安全屏蔽）、Apple Silicon 统一内存（与独立显存严格区分）、AMD ROCm（`rocm-smi`）与 Intel Arc（`xpu-smi`），持久化 7 天主机/节点/GPU 历史时序趋势曲线（`1h`/`24h`/`7d`）；持久化三级优先级任务队列、设备排他租约、通过 `llama.cpp`、`LM Studio` 与 `Ollama` 官方接口加载/卸载模型（含闲置超时与显存压力按需卸载，绝不强杀未知进程）及 ComfyUI 工作流调度                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                          |
| **生产部署与恢复**      | 只读 HTTPS 静态控制台（Caddy）、文件注入密钥、事务性主密钥轮换（`rotate_secrets`）、SQLite 在线 AES-256-GCM 加密备份（`backup`）及 Web 端可视化备份管理（`/backups`：一键创建、完整性校验、下载、定时自动备份与保留份数清理、基于白名单的 WebDAV/OpenList/HTTP PUT 远程同步），以及新卷恢复时自动撤销旧会话与运行凭据                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                    |

---

## 系统架构

```mermaid
flowchart LR
    Browser[浏览器] -->|HTTPS| Edge[Caddy 静态控制台与反代]
    Browser -->|OIDC + PKCE| IdP[身份提供商]
    Edge -->|/api/v1 & /llm/v1| API[Nexus FastAPI 控制平面]
    API --> DB[(SQLite + Alembic)]
    API --> Docker[Docker / 应用目录 / 网络引擎]
    API --> AI[LiteLLM / llama.cpp / ComfyUI]
    Agent[Go Node Agents<br/>Linux · macOS · Windows] -->|主动 HTTPS<br/>Ed25519 签名心跳| Gateway[Nexus 节点网关]
    Gateway --> DB
```

---

## 生产部署

Nexus `v1.1.0` 为 HTTPS 控制台增加应用密码管理器。密码使用部署时配置的密钥进行加密，并随加密备份保存。完整步骤见 [上线、升级与恢复指南](docs/deployment/production.md)。

---

## 使用 Docker Compose 快速启动

需要运行中的 Docker Engine 及支持 `up --wait` 的 Docker Compose v2 或更新版本。在仓库根目录构建并初始化本地管理员：

```sh
docker compose config --quiet
docker compose up --build --wait --wait-timeout 90
docker compose exec api python -m nexus_server.admin admin
```

初始化命令会交互式要求输入并确认至少 12 个字符的密码。API 容器会在启动前自动运行数据库迁移，SQLite 文件写入 `nexus-data` 命名卷。

- **控制台**：`http://127.0.0.1:5173`
- **交互式 API 文档**（开发模式）：`http://127.0.0.1:8000/docs`

用 `docker compose logs api web` 查看启动日志，用 `docker compose down` 停止容器并保留数据库。如果本机端口已被占用，将 `.env.example` 复制为 `.env` 并修改端口。

> macOS 上如果终端找不到 Docker Desktop 的 CLI，可先运行 `export PATH="/Applications/Docker.app/Contents/Resources/bin:$PATH"`。

### 按需启用功能叠加配置

- **启用 Docker 管理（`compose.docker.yaml`）**：为 API 进程授予本地 Docker Unix socket 访问权限。候选列表仅包含带 `io.nexus.managed=true` 标签的容器，注册后以完整 64 位容器 ID 授权。
  ```sh
  docker compose -f compose.yaml -f compose.docker.yaml up --build --wait --wait-timeout 90
  ```
  Linux 上若 socket 路径或组 ID 不同，可在 `.env` 中设置 `NEXUS_DOCKER_SOCKET_PATH` 和 `NEXUS_DOCKER_GID`。详见 [Docker socket 安全边界](docs/security/foundation.md)。
- **注册外部服务**：在 **应用 → 注册应用** 中选择 **外部服务**。若需健康检查，将 API 进程可直接访问的完整探测网址加入 `NEXUS_HEALTH_TARGETS`（逗号分隔）并重启 API。
- **从应用目录部署**：启用 `compose.docker.yaml` 后打开 **应用目录**，选择固定版本并点击 **检查并预览**，核对镜像大小、端口、数据卷、端口冲突与生成的 Compose YAML，再确认 **部署**。更新会基于数据卷副本验证并在失败时自动回退；移除时明确选择保留数据或输入应用名永久删除自有卷。详见 [目录模板规范](catalog/README.md)。
- **启用 AI 服务（`compose.ai.yaml` + `compose.ai-clients.yaml`）**：启动 LiteLLM、ComfyUI、SillyTavern、Open WebUI 与 code-server。在 **模型网关** 配置服务商、模型路由、应用密钥与 Token 用量，在 **工作流** 提交 ComfyUI 工作流并实时查看进度与结果。详见 [AI 服务部署与验收](docs/deployment/ai-services.md)。
- **启用网络管理（`compose.network.yaml`）**：在 **网络规则** 管理 Caddy 域名反代、TLS 状态、CIDR 访问控制以及应用级 Mihomo / sing-box 出站，支持差异预览、原生校验与失败自动回滚。详见 [网络管理指南](docs/deployment/network-management.md)。
- **启用跨设备节点（`compose.nodes.yaml`）**：启动专用 HTTPS 节点网关。在 **节点** 页面签发一次性邀请码、监控 Linux / Windows / macOS Agent 心跳与资源，并操作授权的远程容器。预编译二进制可在 [GitHub Releases](https://github.com/thomasjjjjkooo-ops/Nexus/releases) 获取。详见 [分布式节点指南](docs/deployment/distributed-nodes.md)。
- **启用 GPU 资源与任务队列（`compose.compute.yaml`）**：在 **GPU 与任务** 查看节点 GPU 指标，为 `llama.cpp` 与 ComfyUI 配置执行器并提交优先级任务。详见 [GPU 部署与复验指南](docs/deployment/gpu-compute.md)。

---

## 原生开发

需要 Python 3.12+、`uv 0.11.6`、Node.js 24 与 Go 1.26.12+（版本记录在 `.python-version`、`.node-version` 与 `apps/agent/go.mod`）。

在仓库根目录启动 API：

```sh
uv sync --locked --directory apps/server
uv run --locked --directory apps/server alembic upgrade head
uv run --locked --directory apps/server python -m nexus_server.admin admin
uv run --locked --directory apps/server uvicorn nexus_server.main:app --reload --host 127.0.0.1 --no-proxy-headers
```

在另一个终端启动控制台：

```sh
npm ci
npm run dev
```

原生 SQLite 默认位于 `apps/server/nexus.db`（可通过 `NEXUS_DATABASE_URL` 覆盖）。按需设置 `NEXUS_API_TARGET`、`NEXUS_HEALTH_TARGETS`、`NEXUS_ALLOWED_HOSTS` 与 `NEXUS_DOCKER_SOCKET`。

> **Windows 原生开发说明**：在 PowerShell 中通过 `$env:NEXUS_DATABASE_URL = "sqlite:///..."` 设置环境变量（SQLite 路径请使用正斜杠 `/`）。Windows 下的本地容器管理请配合 Docker Desktop 的 Compose 叠加配置，或使用 Windows Node Agent（`npipe:////./pipe/docker_engine`）。仓库已通过 `.gitattributes` 统一 LF 换行符以保持 Prettier 校验一致。

---

## 验证与开发

```sh
# 后端代码检查与单元测试/集成测试
uv run --locked --directory apps/server ruff check . ../../tests
uv run --locked --directory apps/server ruff format --check . ../../tests
uv run --locked --directory apps/server pytest

# 前端检查、构建与 Playwright E2E
npm run lint
npm run format:check
npm run build
npx playwright install chromium
npm run test:e2e

# Go Node Agent 检查与测试
cd apps/agent && gofmt -l . && go vet ./... && go test ./...
```

修改后端 API 模型后，运行以下命令同步更新 OpenAPI 规范与 TypeScript 类型：

```sh
npm run contracts:generate
```

`tests/integration/smoke_*.py` 提供针对容器管理、应用目录、AI 服务、网络管理、分布式节点、GPU 调度及生产 HTTPS / OIDC / 备份恢复的独立 Docker Compose 验收脚本（自动创建并清理临时测试项目）。

---

## 相关文档

- [架构决策（ADR 0001）](docs/architecture/0001-control-plane.md)
- [安全模型与边界](docs/security/foundation.md)
- [第三方集成入口](docs/architecture/integration-survey.md)
- [生产上线、升级与恢复](docs/deployment/production.md)
- [变更日志](CHANGELOG.md)

## 许可证

本项目采用 [Apache-2.0 许可证](LICENSE)。
