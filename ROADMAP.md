# Nexus 路线图

## 第 0 阶段 · 项目初始化

- [x] 初始化本地 Git 和 Monorepo
- [x] 建立 React 和 FastAPI 项目
- [x] 建立 SQLite、Alembic 首次迁移和统一 API 契约
- [x] 提供 Docker Compose 开发配置
- [x] 配置 lint、格式化和 GitHub Actions
- [x] 建立 AGENTS.md、架构说明和基础安全模型
- [x] 配置 pytest 与 Playwright，并覆盖健康检查、迁移和错误反馈

### 第 0 阶段验收记录

2026-12-04 在 macOS 26.4 arm64 上使用 Python 3.12.11、Node.js 24.23.0 和 Chromium 验证。

- 5 项 pytest 和 2 项 Playwright 测试通过，覆盖空库迁移、重复升级、降级后恢复、API 就绪、浏览器隔离和刷新重试。
- Ruff、ESLint、Prettier、TypeScript 类型检查和 Vite 构建通过。工作流通过 actionlint 静态检查。
- Compose 5.8.1 配置检查通过。安装 Docker Desktop 后，已用 Engine 29.10.1 对第 0 阶段提交单独构建、启动并验证代理后的健康接口。

## 第 1 阶段 · 单机控制台

- [x] 管理员初始化、登录、持久化会话和退出
- [x] 单机总览与 CPU、内存、磁盘和网络监控
- [x] 应用注册、编辑、配置持久化与应用原生入口
- [x] Adapter 基础框架、外部服务接入和独立健康检查
- [x] Docker 容器授权、状态、启动、停止、重启和日志
- [x] 基础审计日志

### 第 1 阶段验收记录

- 8 项 pytest 与 3 项 Chromium 测试通过，覆盖迁移、登录、应用注册、系统指标、健康状态、离线反馈、审计和窄屏操作布局。
- Docker Desktop 实跑覆盖未授权容器拒绝、真实容器生命周期和日志、离线探测、API 重启后复用会话和应用配置。浏览器实点了 Docker 的停止、启动、重启和日志入口。测试容器与数据卷使用独立项目。
- GitHub Actions 已加入容器验收步骤。远程运行记录待仓库推送后生成。

## 第 2 阶段 · 应用目录和部署

- [x] YAML 模板规范与十个固定镜像模板
- [x] 应用目录、参数表单和 Docker Compose 配置预览
- [x] Docker 权限、镜像架构、资源及端口预检查
- [x] 持久化部署进度与真实 Docker 错误
- [x] 指定版本更新、失败恢复、保留或删除数据

### 第 2 阶段验收记录

- 在 Docker Desktop 的独立测试项目中部署 Caddy，验证占用端口预检查、成功更新、API 重启后恢复操作记录、移除后恢复，以及明确删除测试卷。
- 测试候选版本故意改写数据副本并启动失败。旧 Caddy 和原始文件内容恢复正常，部署页面可读取实际 Docker 失败原因。
- 十种模板的二十份固定版本配置通过 Docker Compose 校验。Mihomo 和 sing-box 在独立容器中完成启动检查。OpenList 使用 UID 1001 写入初始化后的数据卷，`/ping` 返回 HTTP 200。
- 11 项 pytest、4 项 Chromium 测试和第 1 阶段 Docker Desktop 回归通过。GitHub Actions 已接入目录验收脚本，本地静态检查通过。

## 第 3 阶段 · AI 服务集成

- [x] 接入 LiteLLM，支持供应商配置、模型注册和连接测试
- [x] 签发和撤销独立应用密钥，按模型和客户端汇总 Token 用量
- [x] 实现 ComfyUI Adapter、API 格式工作流提交、WebSocket 进度和图片结果
- [x] 接入 SillyTavern、Open WebUI 和 code-server

### 第 3 阶段验收记录

- 在 macOS arm64 上使用 Docker Desktop Engine 29.10.1 和 Compose 5.8.1。Open WebUI 和 SillyTavern 分别使用独立密钥，通过 Nexus 与 LiteLLM 调用了同一个本地 CPU 模型。Open WebUI 的普通和 SSE 调用均通过，Nexus 分别记录了两个客户端的 Token。code-server 终端成功读取模型列表。
- Nexus 提交内置节点工作流后，WebSocket 收到已提交、执行中和完成状态，记录了 6 条 ComfyUI 上游事件。结果接口返回有效的 64×48 PNG，Chromium 从 Nexus 页面再次提交并成功预览结果。
- 检查了验收容器的普通日志，未发现本次生成的供应商密钥、应用密钥或测试提示标记。14 项 pytest、4 项 Chromium 回归及格式和构建检查通过。

## 第 4 阶段 · 入站与出站管理

- [x] 接入 Caddy 域名和反向代理规则，支持路径优先级、TLS 状态、CIDR 访问控制和 WebSocket
- [x] 接入 Mihomo 与 sing-box，支持节点、代理组和应用级 HTTP(S) 出站
- [x] 显示脱敏配置差异，使用组件原生命令校验，应用后检查可达性并自动回滚
- [x] 将 Caddy 管理接口保留在容器回环地址，独立保护 Nexus 管理入口

### 第 4 阶段验收记录

- 在 Docker Desktop Engine 29.10.1 和 Compose 5.8.1 上，从 Chromium 创建并应用真实 Caddy 路由。验证了更具体的路径优先、CIDR 拒绝、可信本地 CA 的 HTTPS，以及 ComfyUI WebSocket 的 HTTP 101 升级。
- ComfyUI 与 code-server 分别通过 Mihomo 和 sing-box 发请求，实际通过同一认证代理。随后用浏览器将 code-server 单独切换为直连，确认 ComfyUI 仍使用原代理。
- 拒绝了重复路由和过期版本。有效语法的不可达配置加载后自动回滚，旧规则恢复并通过请求验证，恢复文件的 SHA-256 校验值与原文件一致。重启 API 后保留有效版本与 TLS 状态。
- Caddy 管理端口及两个应用代理端口均未发布。验收日志与配置差异未发现测试凭据。16 项 pytest、4 项 Chromium 回归及构建检查通过。

## 第 5 阶段 · 分布式节点

- [x] Go Agent 和独立 HTTPS 网关，支持一次性邀请、Ed25519 身份、加密状态和签名心跳
- [x] 节点资源指标、能力声明、分组标签、身份撤销和离线恢复
- [x] 远程 Docker 清单、启停、重启和日志，按节点授权并复核容器标签
- [x] 编译 Linux amd64/arm64、Windows amd64、macOS arm64

### 第 5 阶段验收记录

- 在同一台 Mac 上运行原生 macOS Agent 和 Docker Desktop Linux 环境中的独立 Agent。两个节点有独立密钥和权限，并通过同一 HTTPS 网关注册及上报真实 CPU、内存和磁盘指标。Windows amd64 与 Linux amd64 通过交叉编译。
- 从 Chromium 读取 Linux 节点上真实容器的日志，并通过节点 API 启动、停止和重启容器。普通日志没有出现本次验收凭据，未授权节点与容器的操作请求被拒绝。
- 停止 Linux Agent 后，控制台在心跳超时后标记离线且保留指标。删除一次性邀请后，用原身份重连并再次读取容器日志。测试验证重放拒绝、隔离命令领取和撤销身份。

## 第 6 阶段 · GPU 资源管理与任务调度

- [x] Go Agent 上报 NVIDIA GPU 指标与 Apple Silicon GPU 信息，分开记录独立显存和统一内存
- [x] 持久化 GPU 资源、任务优先级、设备分配、运行结果及取消状态
- [x] 资源不足时安全排队，节点离线时停止分配，恢复后重新评估可用性
- [x] 接入 llama.cpp 模型生命周期和 ComfyUI 工作流，按归属及空闲状态卸载模型

### 第 6 阶段验收记录

- macOS 原生 Agent 上报真实 Apple M3。Docker Desktop 内的 Nexus 把推理任务分配到原生 Metal 后端，llama.cpp 确认 SmolLM2 的 31/31 层卸载到 GPU。Apple 统一内存单独展示。
- 从 Chromium 提交 CPU 推理。记录真实 llama.cpp 模型的加载、显式卸载与闲置自动卸载。通过任务队列提交 ComfyUI 工作流并获得有效的 64×48 PNG。
- 超出可用内存的任务留在队列，可显式取消。停止 Agent 后识别 GPU 节点离线，重连后重新评估资源。重启 API 后任务记录与结果仍可读取。
- NVIDIA 监控在本机通过固定测试数据与跨平台构建验证。实机流程使用 Metal、CPU 与 ComfyUI 内置节点。

## 第 7 阶段 · 生产上线准备

- [x] 增加 HTTPS 静态控制台、OIDC 授权码登录、四种角色和计算任务归属
- [x] 增加生产密钥文件和供应商存储密钥轮换
- [x] 增加 SQLite 加密在线备份、完整性检查、独立数据卷恢复和恢复后的凭据撤销
- [x] 增加管理 API 限流、依赖审计和 CI 生产验收
- [x] 提供 [上线、升级与恢复指南](docs/deployment/production.md) 和 v1.0.0 版本准备

### 第 7 阶段验收记录

- 在 macOS arm64 的 Docker Desktop 上用真实 Keycloak 和 Chromium 验证 HTTPS、OIDC、观察者权限；数据库迁移覆盖空库、带旧账号和 GPU 任务的 0007 数据库及反向迁移。
- 使用 20 个独立的 Linux Agent 身份、100 个已登记应用和 120 个同源 HTTPS 请求验证容量。本次采样中，管理 API 的 P95 为 163.0 ms，API RSS 为 100.7 MiB，采样 Agent RSS 为 10.6 MiB。
- 在新项目卷恢复加密在线快照，重启 API 后检查应用记录、过期会话和外部身份撤销。Python、npm 和 Go 锁定依赖的已知漏洞扫描通过。

### Windows 原生兼容性验收记录

2026-12-05 在 Windows (win32) 上使用 Python 3.12.13（`uv 0.11.11`）、Node.js 24.16.0、Go 1.26.11、Docker Desktop 29.10.1（Compose v5.8.1）与 Chromium 159 验证。

- 后端 33 项 pytest、前端 5 项标准无头 Playwright E2E（含 `chromium-headless-shell`）、Go Node Agent 5 项单元测试（`gofmt`、`go vet`、`go test` 及 `windows/amd64` / `linux/amd64` 构建）全部通过；Ruff、ESLint、Prettier（全仓已跟踪文件）、TypeScript/Vite 构建及 `npm run contracts:generate` 契约一致性检查通过。
- 原生 `alembic upgrade head` + `uvicorn` 实机探针验证通过，`GET /api/v1/system/status` 正常返回 Windows 本机监控指标。
- Docker Desktop 实机运行以下集成验收全部通过：
  - `tests/integration/smoke_compose.py`（Phase 1：镜像构建、未授权容器拒绝、容器启停/重启/日志、离线探测、API 重启持久化与审计）。
  - `tests/integration/smoke_catalog.py`（Phase 2：Caddy 与 OpenList 模板校验、端口冲突预检、更新失败自动回滚、升级、API 重启与数据卷保留/恢复/删除）。
  - `tests/integration/smoke_nodes.py`（Phase 5：Windows 原生 `nexus-agent.exe` 与 Linux 容器 Agent 双节点同时接入独立 HTTPS 网关、Chromium 浏览器读取远程容器日志、作用域内容器启停重启、离线保留指标、删除邀请码后密钥重连及身份撤销）。
- 尚待按需在 Windows 宿主机复验的其余大型重镜像编排脚本：`smoke_ai.py`、`smoke_network.py`、`smoke_compute.py` 与 `smoke_production.py`（含 Keycloak/LiteLLM/ComfyUI/llama.cpp 等大型上游镜像，已在 GitHub Actions Ubuntu CI 持续验收）。

### LM Studio 高级功能验收记录

2026-12-06 在 Windows (win32) 上使用 Python 3.12.13（`uv`）、Node.js 24 与 Chromium 验证：

- 后端 44 项 pytest（新增 `test_lmstudio.py` 与 `test_lmstudio_api.py` 及 Alembic `0011` 空库/已有库升级与降级回归）全部通过，覆盖原生 v1 与旧版 v0/OpenAI 协议回退、白名单校验、加密令牌与主密钥轮换、备份恢复下载隔离、参数化加载/卸载、下载进度追踪、有状态原生推理/推理强度/MCP 插件、模型网关一键同步及 GPU 调度器 `lmstudio` 执行器。
- 前端 ESLint、Prettier、TypeScript、Vite 构建、`npm run contracts:generate` 契约同步以及全部 Playwright E2E（含新增 `tests/e2e/lmstudio.spec.ts`）全部通过。
- 尚待验证：本机未安装运行的 LM Studio 桌面服务实例，上述测试基于核对官方 LM Studio REST API（0.4+ 原生 v1 / 0.3.x v0）后的本地 HTTP 替身完成；接入真实运行中的 LM Studio 实例后可按需实测大型 GGUF/MLX 模型加载耗时、真实下载流与本地 `mcp.json` 插件调用。

### 节点维护模式与远程容器暂停/恢复验收记录

2026-12-06 在 Windows (win32) 上使用 Python 3.12.13（`uv`）、Node.js 24、Go 1.26 与 Chromium 验证：

- Go Agent：`gofmt`、`go vet`、5 项 `go test`（含 `pause`/`unpause` 请求路径与只读拒绝校验）以及 `windows/amd64`、`linux/amd64` 交叉编译全部通过。
- 后端：Ruff lint 与格式检查（83 个文件）、46 项 `pytest`（覆盖 Alembic `0012` 升级/降级回归、远程容器 `pause`/`unpause` 状态前置校验与心跳闭环、节点维护模式优雅排空、可选强制取消运行中任务与模型卸载，以及 `0012` 加密备份恢复）全部通过。
- 前端与契约：`npm run contracts:generate`、ESLint、Prettier（受影响文件）、TypeScript/Vite 构建及全部 9 项 Playwright E2E（含新增 `tests/e2e/nodes.spec.ts` 覆盖中英双语维护切换与容器暂停/恢复按钮）全部通过。
- 尚待验证：`darwin/arm64` 交叉编译（需拉取 macOS 平台依赖）与接入真实远程节点容器执行 `docker pause`/`unpause` 的实机冒烟演练；升级已有远程节点前需重新编译部署新版 `nexus-agent` 以获得 `pause`/`unpause` 支持。

### CSS 自定义界面验收记录

2026-12-06 在 Windows (win32) 上使用 Python 3.12.13（`uv`）、Node.js 24 与 Chromium 验证：

- 后端：Ruff lint 与格式检查（87 个文件）、69 项 `pytest`（含新增 `tests/unit/test_appearance.py` 20 项安全校验单测、`tests/integration/test_appearance_api.py` 3 项 CRUD/RBAC/审计/加密备份恢复测试，以及 `tests/integration/test_database_and_api.py` 中 Alembic `0013` 空库升级、已有库升级与降级回归）全部通过。
- 前端与契约：`npm run contracts:generate`、ESLint、Prettier（受影响文件）、TypeScript/Vite 构建及全部 11 项 Playwright E2E（含新增 `tests/e2e/appearance.spec.ts` 覆盖内置主题预设、快捷变量同步、实时预览、`@import` 安全拦截、重载持久化、`?safe-css=1` 安全模式恢复、中英切换、重置与审计日志，以及严格生产 `Content-Security-Policy: default-src 'self'` 探针）全部通过。
- 尚待验证：经由生产 Caddy 静态容器实机部署后，在真实 HTTPS 入口下复核桌面端与移动端浏览器上的长样式表渲染表现。

### 告警规则与通知中心验收记录

2026-12-06 在 Windows (win32) 上使用 Python 3.12.13（`uv`）、Node.js 24 与 Chromium 验证：

- 后端：Ruff lint 与格式检查通过，73 项 `pytest`（含新增 `tests/unit/test_notifications.py`、`tests/integration/test_alerts_api.py` 与 Alembic `0014` 空库/已有库升降级回归）全部通过，覆盖 HTTP/SMTP 白名单校验、重定向拦截、Webhook HMAC/Bearer 与多渠道格式化、节点维护期自动静默、冷却期去重、RBAC 只读隔离、主密钥轮换及加密备份恢复。
- 前端与契约：`npm run contracts:generate`、ESLint、TypeScript/Vite 构建及全部 12 项 Playwright E2E（含新增 `tests/e2e/alerts.spec.ts`）全部通过。
- 尚待验证：对接真实公网 Telegram / Discord / 飞书 / 钉钉 / Bark 与 SMTP 服务器时的外网投递表现（测试环境已通过受控本地 HTTP 替身完成全链路闭环验证）。

### Ollama 原生管理与计算执行器验收记录

2026-12-06 在 Windows (win32) 上使用 Python 3.12.13（`uv`）、Node.js 24 与 Chromium 验证：

- 后端：Ruff lint 与格式检查通过，76 项 `pytest`（含新增 `tests/unit/test_ollama.py`、`tests/integration/test_ollama_api.py` 与 Alembic `0015` 空库/已有库升降级回归）全部通过，覆盖官方 Ollama REST API 探测/加载/卸载/拉取/删除、`NEXUS_AI_TARGETS` 白名单拦截、加密 Bearer 令牌主密钥轮换、备份恢复拉取任务隔离、一键同步至 LiteLLM 模型网关以及 GPU 调度器 `kind: "ollama"` 执行器接入。
- 前端与契约：`npm run contracts:generate`、ESLint、TypeScript/Vite 构建及全部 13 项 Playwright E2E（含新增 `tests/e2e/ollama.spec.ts`）全部通过。
- 尚待验证：本机未运行真实 Ollama 服务实例，上述验证基于对照 Ollama 官方 REST API 实现的本地 HTTP 替身完成；接入真实 Ollama 实例后可按需实测大型 GGUF 拉取耗时与多卡显存卸载行为。

### AI 网关配额、费用统计与模型回退验收记录

2026-12-06 在 Windows (win32) 上使用 Python 3.12.13（`uv`）、Node.js 24 与 Chromium 验证：

- 后端：Ruff lint 与格式检查通过，77 项 `pytest`（含新增 `tests/integration/test_ai_quotas_fallback.py` 与 Alembic `0016` 空库/已有库升降级回归）全部通过，覆盖模型单价与回退链路更新、自引用拒绝、普通与 SSE 流式请求失败自动回退及响应头标记、日/月 Token 配额 `429 ai_quota_exceeded`、日/月预算 `402 ai_budget_exceeded` 拦截以及 `24h`/`7d`/`30d` 费用与用量聚合趋势。
- 前端与契约：`npm run contracts:generate`、ESLint、TypeScript/Vite 构建及全部 14 项 Playwright E2E（含新增 `tests/e2e/ai_quotas.spec.ts`）全部通过。
- 尚待验证：在生产 LiteLLM 多上游实例并发高流量下观察长时间窗口（30 天）聚合查询延迟与真实上游流式中断场景。

### Web 端备份管理与定时自动备份验收记录

2026-12-06 在 Windows (win32) 上使用 Python 3.12.13（`uv`）、Node.js 24 与 Chromium 验证：

- 后端：Ruff lint 与格式检查通过，79 项 `pytest`（含新增 `tests/unit/test_backup_storage.py`、`tests/integration/test_backups_api.py` 与 Alembic `0017` 空库/已有库升降级回归）全部通过，覆盖在线 AES-256-GCM 加密备份、完整性校验与篡改归档拦截、下载与删除、远程白名单校验与重定向拦截、主密钥轮换重加密、定时触发与按保留份数自动清理磁盘旧快照。
- 前端与契约：`npm run contracts:generate`、ESLint、TypeScript/Vite 构建及全部 15 项 Playwright E2E（含新增 `tests/e2e/backups.spec.ts`）全部通过。
- 尚待验证：对接真实公网/内网 OpenList WebDAV 与预签名 S3 端点上传大型备份归档时的超时与并发表现。

### ComfyUI 参数化工作流表单与作品画廊验收记录

2026-12-06 在 Windows (win32) 上使用 Python 3.12.13（`uv`）、Node.js 24 与 Chromium 验证：

- 后端：Ruff lint 与格式检查通过，81 项 `pytest`（含新增 `tests/unit/test_comfyui.py` 参数校验与安全注入单测、`tests/integration/test_comfy_params_gallery.py` 工作流参数更新/越界拦截/画廊检索测试及 Alembic `0018` 空库/已有库升降级回归）全部通过。
- 前端与契约：`npm run contracts:generate`、ESLint、TypeScript/Vite 构建及全部 16 项 Playwright E2E（含新增 `tests/e2e/comfy_gallery.spec.ts` 覆盖参数自动提取保存、画廊搜索过滤、灯箱预览、一键复现参数回填与中英切换）全部通过。
- 尚待验证：接入真实 GPU ComfyUI 实例验证多批次多输出节点工作流的参数注入与大图预览加载表现。

### 多机本地模型资产清点验收记录

2026-12-06 在 Windows (win32) 上使用 Python 3.12.13（`uv`）、Node.js 24、Go 1.26 与 Chromium 验证：

- Go Agent：`gofmt`、`go vet`、6 项 `go test`（含 `models_test.go` 扩展名过滤、分类、指纹摘要、符号链接越界拦截与缓存间隔验证）以及 `windows/amd64`、`linux/amd64` 交叉编译全部通过。
- 后端：Ruff lint 与格式检查（`apps/server` 及 `tests` 共 110 个文件）、83 项 `pytest`（含新增 `tests/integration/test_model_inventory.py` 路径穿越拦截、本机扫描、节点心跳同步、跨机重复检测与重扫审计，以及 Alembic `0019` 空库/已有库升降级回归）全部通过。
- 前端与契约：`npm run contracts:generate`、ESLint、TypeScript/Vite 构建及全部 17 项 Playwright E2E（含新增 `tests/e2e/models.spec.ts`）全部通过。
- 尚待验证：在挂载 TB 级共享存储与数千个权重文件的多节点真实集群中观察首次扫描耗时与心跳负载表现。

### 统一 MCP Server 注册、健康检查与受控网关验收记录

2026-12-06 在 Windows (win32) 上使用 Python 3.12.13（`uv`）、Node.js 24 与 Chromium 验证：

- 后端：Ruff lint 与格式检查（`apps/server` 及 `tests` 共 115 个文件）、90 项 `pytest`（含新增 `tests/unit/test_mcp.py` 覆盖白名单/重定向拦截/Streamable HTTP JSON 与 SSE 响应解析/SSE 回退/非法头校验、`tests/integration/test_mcp_api.py` 覆盖注册探测/工具发现/隔离令牌网关转发/越权与吊销拦截/主密钥轮换重加密/备份恢复自动吊销，以及 Alembic `0020` 空库/已有库升降级回归）全部通过。
- 前端与契约：`npm run contracts:generate`、ESLint、TypeScript/Vite 构建及全部 18 项 Playwright E2E（含新增 `tests/e2e/mcp.spec.ts` 覆盖服务器注册、探测与工具目录展开、隔离令牌与 `mcpServers` JSON 生成、吊销与中英切换）全部通过。
- 尚待验证：接入真实长连接 SSE MCP Server 及高并发多客户端持续 JSON-RPC 会话保持时的超时与上游会话重建表现。

### 容器实时流式日志（SSE）与资源占用监控验收记录

2026-12-06 在 Windows (win32) 上使用 Python 3.12.13（`uv`）、Node.js 24、Go 1.26 与 Chromium 验证：

- Go Agent：`gofmt`、`go vet`、7 项 `go test`（含新增 `TestDockerInventoryCollectsRunningContainerStats` 验证受控容器 CPU%、内存扣减缓存、网络收发与 PIDs 解析）及 `windows/amd64`、`linux/amd64` 交叉编译全部通过。
- 后端：Ruff lint 与格式检查（`apps/server` 及 `tests` 共 117 个文件）、94 项 `pytest`（含新增 `tests/unit/test_docker_stats_logs.py` 与 `tests/integration/test_docker_stream_and_stats.py` 覆盖 Stats 解析、外部应用 409 拒绝、多路复用流式日志拆帧与 `app.logs.stream` 审计记录）全部通过。
- 前端与契约：`npm run contracts:generate`、ESLint、TypeScript/Vite 构建及全部 18 项 Playwright E2E（含更新 `tests/e2e/nodes.spec.ts` 校验远程容器 CPU/内存资源占用展示）全部通过。
- 尚待验证：连接真实 Docker Engine 长时间持续输出高频日志时的 SSE 浏览器内存占用与反向代理超时配置表现。

### 主机与 GPU 历史时序曲线验收记录

2026-12-06 在 Windows (win32) 上使用 Python 3.12.13（`uv`）、Node.js 24 与 Chromium 验证：

- 后端：Ruff lint 与格式检查（`apps/server` 及 `tests` 共 120 个文件）、95 项 `pytest`（含新增 `tests/integration/test_metrics_history.py` 覆盖主机 30s 节流采样、7 天过期清理、远程节点与 GPU 采样、120 点降采样与 `/api/v1/metrics/scopes|history`，以及 Alembic `0021` 空库/已有库升降级回归）全部通过。
- 前端与契约：`npm run contracts:generate`、ESLint、TypeScript/Vite 构建及全部 19 项 Playwright E2E（含新增 `tests/e2e/metrics_history.spec.ts` 覆盖总览主机曲线、时间窗切换、GPU 遥测曲线与中文切换）全部通过。
- 尚待验证：多节点持续运行 7 天满载采样下 SQLite 查询与清理任务的长期磁盘占用表现。

### 异构 GPU 遥测（AMD ROCm / Intel Arc）与 Agent 版本管理验收记录

2026-12-06 在 Windows (win32) 上使用 Python 3.12.13（`uv`）、Node.js 24、Go 1.26 与 Chromium 验证：

- Go Agent：`gofmt`、`go vet`、9 项 `go test`（含新增 `TestROCmDevicesParsing` 与 `TestIntelDevicesParsing` 验证 `rocm-smi` 与 `xpu-smi` JSON 解析）及 `windows/amd64`、`linux/amd64` 交叉编译全部通过。
- 后端：Ruff lint 与格式检查（`apps/server` 及 `tests` 共 121 个文件）、96 项 `pytest`（含新增 `tests/integration/test_heterogeneous_gpu_and_agent_version.py` 覆盖 `rocm`/`intel` GPU 协议与 `/api/v1/gpu` 展示，以及 `/api/v1/nodes` 版本落后检测与缺失能力识别）全部通过。
- 前端与契约：`npm run contracts:generate`、ESLint、TypeScript/Vite 构建及全部 19 项 Playwright E2E（含更新 `tests/e2e/nodes.spec.ts` 与 `tests/e2e/metrics_history.spec.ts` 验证升级提示与 `AMD ROCm` 显卡渲染）全部通过。
- 尚待验证：本机未装配真实 AMD ROCm 与 Intel Arc 独立显卡，上述遥测解析基于官方 `rocm-smi`/`xpu-smi` JSON 夹具完成；接入真实硬件后可实测多卡温度、功耗与显存采样。

### 应用目录扩展（AI 模板 + 自定义导入）与密钥库联动验收记录

2026-12-06 在 Windows (win32) 上使用 Python 3.12.13（`uv`）、Node.js 24 与 Chromium 验证：

- 后端：Ruff lint 与格式检查（`apps/server` 及 `tests` 共 123 个文件）、98 项 `pytest`（含扩展 `tests/unit/test_catalog.py` 验证 16 个内置模板渲染、自定义模板安全拦截与密钥绑定格式化；新增 `tests/integration/test_catalog_custom_and_secrets.py` 验证自定义 YAML 导入/冲突/不安全拦截/删除审计与 `secret:<id>` 密码库预览脱敏和 `DeploymentWorker.resolve_secrets` 解密；以及 Alembic `0022` 空库/已有库升降级回归）全部通过。
- 前端与契约：`npm run contracts:generate`、ESLint、TypeScript/Vite 构建及全部 20 项 Playwright E2E（含扩展 `tests/e2e/catalog.spec.ts` 验证新增 AI 模板展示、导入自定义 YAML、绑定密码管理器条目、预览仅显示 `${NEXUS_SECRET_...}` 且无明文泄露以及删除自定义模板）全部通过。
- 尚待验证：在具备公网镜像拉取权限的 Docker Engine 宿主机上逐一实测 6 个新增模板（`vllm`/`n8n`/`qdrant`/`speaches`/`kokoro-tts`/`searxng`）的真实上游镜像摘要拉取与容器启动健康检查。

### Web 端用户 / 会话治理与 TOTP MFA 验收记录

2026-12-06 在 Windows (win32) 上使用 Python 3.12.13（`uv`）、Node.js 24 与 Chromium 验证：

- 后端：Ruff lint 与格式检查（`apps/server` 及 `tests` 共 128 个文件）、101 项 `pytest`（含新增 `tests/unit/test_totp.py` RFC 6238 向量与恢复码单测、`tests/integration/test_security_iam_mfa.py` 覆盖本地账户创建/角色与停用/最后一个管理员保护、多账户登录、TOTP 绑定/轮换主密钥/二步挑战/一次性恢复码消费、自助改密、活跃会话查看与强制下线以及管理员重置 MFA，以及 Alembic `0023` 空库/已有库升降级回归）全部通过。
- 前端与契约：`npm run contracts:generate`、ESLint、TypeScript/Vite 构建及全部 21 项 Playwright E2E（含新增 `tests/e2e/security.spec.ts` 覆盖 `/security` MFA 配置与恢复码生成、本地用户创建/停用、会话列表与中英双语切换）全部通过。
- 尚待验证：在真实多终端 HTTPS 反向代理部署环境下使用手机身份验证器（Google Authenticator / Bitwarden / 1Password）扫码 `otpauth://` URI 实测时钟偏移与并发会话吊销表现。

### 审计日志多条件搜索与安全导出验收记录

2026-12-06 在 Windows (win32) 上使用 Python 3.12.13（`uv`）、Node.js 24 与 Chromium 验证：

- 后端：Ruff lint 与格式检查（`apps/server` 及 `tests` 共 130 个文件）、103 项 `pytest`（含新增 `tests/unit/test_audit_export.py` 验证 CSV 公式注入中和、`tests/integration/test_audit_search_export.py` 验证 `/audit` 向后兼容、`/audit/search` 多条件筛选与分页、`/audit/export?format=csv|json` 安全响应头/公式中和及 `audit.export` 审计事件）全部通过。
- 前端与契约：`npm run contracts:generate`、ESLint、TypeScript/Vite 构建及全部 22 项 Playwright E2E（含新增 `tests/e2e/audit.spec.ts` 覆盖 `/audit` 动作分组/结果/关键词筛选、CSV 与 JSON 导出下载及中文切换）全部通过。
- 尚待验证：在数十万条历史审计记录规模下，结合反向代理流式下载大体积 CSV/JSON 导出文件时的内存与响应耗时表现。

### 全局命令面板（`Ctrl+K` / `Cmd+K`）与快捷操作验收记录

2026-12-06 在 Windows (win32) 上使用 Python 3.12.13（`uv`）、Node.js 24 与 Chromium 验证：

- 后端：Ruff lint 与格式检查（`apps/server` 及 `tests` 共 130 个文件）、全部 103 项 `pytest` 回归通过。
- 前端与 E2E：Prettier、ESLint、TypeScript/Vite 构建及全部 23 项 Playwright E2E（含新增 `tests/e2e/command_palette.spec.ts` 覆盖 `Ctrl+K` 唤起与自动聚焦、MCP 网关检索回车跳转、侧边栏触发按钮、`ArrowDown`/`Esc` 键盘导航、通过面板切换深色主题与简体中文以及拼音 `shenji` 检索直达审计日志）全部通过。
- 尚待验证：在 macOS Safari / Firefox 环境下实测 `Cmd+K` 快捷键与中文输入法组合输入（IME composition）交互体验。
