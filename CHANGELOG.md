# Change Log

## 未发布

### 升级前后需核对的事项

- 修复 SQLite 从 `0024` 升级到 `0025` 时可能清空 `backup_records.schedule_id` 的问题，并修复 `0012`、`0016`、`0018`、`0025` 有关联数据时的降级。数据库版本仍为 `0025`。已用旧脚本升级的库请对照[升级前备份](docs/deployment/production.md#备份和恢复)核对计划关联，升级不会自动重建已丢失的关联。
- 旧版钉钉渠道请重新保存或执行[密钥轮换](docs/deployment/production.md#密钥文件和轮换)，使已有访问令牌改用加密存储。更换通知、模型、MCP、OpenList 或远程备份目标后，请为新目标配置凭据。
- 应用门户会话绑定应用和主机。调整路由后可能需要重新登录。免登录规则仅支持明确的路径前缀及可选的末尾 `/*`。OpenList 宿主机挂载需要 API 和 Docker 守护进程都能看到[相同的绝对目录](docs/deployment/openlist.md#mounting-host-directories)。

### 修复与验证

- 修复并发登录重复消费 MFA 恢复码、启用 MFA 后可重复初始化、门户会话串用和 Caddy 转发身份头及管理 Cookie 的问题。修正告警与 Ollama 审计字段，校验 SMTP 服务器证书。
- 修复机器人返回业务错误或 SMTP 部分拒收时仍记录为发送成功的问题。代理转发机器人通知时请保留[原服务的 JSON 回执](docs/security/foundation.md)。
- 修复容器升级回滚丢失密码绑定、Compose 变量替换改写模板和密码、OpenList 重置密码时凭据进入宿主机命令行的问题。备份下载经校验再发布，分开执行本地与远程保留策略，避免上游故障误删有效副本。
- 修复外部服务请求长时间占用 SQLite 写锁、部分过期请求覆盖新配置、MCP 初始化与 SSE 会话处理、异常模型回复引发内部错误的问题。控制台按需加载二级页面，开发和生产代理均支持 `/mcp/v1/`。
- 区分工作流提交和画廊筛选控件的无障碍名称。修复 Windows 验收密钥换行导致 llama.cpp 拒绝请求的问题。计算验收支持真实的 NVIDIA 指标上报，并将 Windows 验收模型与网关证书放在独立的临时卷中。
- 修复零值监控指标丢失、同名模型目录冲突、停用清点或撤销节点后仍计入模型总数和大清单导致 Agent 心跳超限的问题。Agent 构建工具链更新到 [Go 1.26.12](https://go.dev/doc/devel/release#go1.26.12)。
- 在 Windows、Docker Desktop Linux 容器、Python 3.12.13、SQLite 3.50.4、Node.js 24.16.0 和 Go 1.26.12 上验证。覆盖数据库迁移、API、Chromium、Windows 与 Linux Agent、部署回滚、应用登录、OIDC、备份恢复、NVIDIA 显存上报和 CPU 推理。
- 真实服务验证包括 OpenList 4.2.0、Syncthing 2.1.7、Ollama 0.20.0、LM Studio v1、MCP Python SDK、Caddy、Mihomo 和 sing-box。SMTP 和 HTTPS 投递针对本地测试接收端验证。
- Docker Desktop 验收使用独立临时卷存放证书、模型和备份。受容器内存限制，使用同一套 LiteLLM、PostgreSQL 和 llama.cpp b12949 服务分阶段验证 Open WebUI、code-server、SillyTavern 和 ComfyUI。全部客户端同时驻留、真实 GPU 推理和外部通知服务投递仍待验证。

## v1.1.0 · 2026-12-05

- 新增 **通用应用登录页面与 Forward-Auth 网关（`/__nexus_auth/*` 与 `/app-auth`）**：
  - 为 ComfyUI、Qdrant、SearXNG、Kokoro TTS、SillyTavern 等没有原生账号密码登录界面的应用提供统一的 Nexus 通用登录页面与前置鉴权能力。
  - 通过 Alembic `0024` 可逆迁移新增 `app_auth_apps`（受保护应用配置、允许角色白名单、会话 TTL 与域名提示）与 `app_auth_sessions`（与控制台 `login_sessions` 严格权限隔离的应用会话，支持 `Host` 绑定，并接入 `/api/v1/health`、账户停用/改角色/改密联动吊销及加密备份恢复自动清理）。
  - 新增 `app_auth.py`：提供严格无内联脚本/样式 CSP 的中英双语自托管通用登录页（`GET/POST /__nexus_auth/login`、`/__nexus_auth/logout`、`/__nexus_auth/styles.css`）与兼容 Caddy `forward_auth` / Nginx `auth_request` / Traefik `forwardAuth` 的 `/__nexus_auth/verify` 接口（自动识别浏览器跳转与 API/WebSocket 401、支持 Argon2id 与二步 TOTP MFA/恢复码、双提交 CSRF 防护、同源相对路径防开放重定向、限流及完整审计日志）。
  - 扩展 `network_policy.py` 与 `/network` 界面：Caddy 入站规则新增 `auth_required`（一键启用 Nexus 通用登录保护）与 `auth_roles`（可选角色白名单），自动渲染 `/__nexus_auth/*` 反代、剥离伪造头与 `forward_auth` 校验，并保留未启用规则配置字节级兼容；同步更新 Vite 开发代理与生产 `production.Caddyfile`。
  - 新增中英双语 `/app-auth`（应用登录网关）控制台页面与 `Ctrl+K` 命令面板检索入口：内置常用无登录应用预设（ComfyUI/Qdrant/SearXNG/Kokoro TTS/SillyTavern）、登录页实时预览、Caddy/Nginx/Traefik 配置片段一键复制，以及应用登录活跃会话查看与强制下线。
- 新增 **全局命令面板（`Ctrl+K` / `Cmd+K`）与快捷操作**：
  - 新增中英双语、无障碍（`dialog`/`combobox`/`listbox`/`option`/`aria-activedescendant`）命令面板 `apps/web/src/command_palette.tsx` 及侧边栏快捷入口按钮，支持 `Ctrl+K` / `Cmd+K` 全局唤起、`↑`/`↓`/`Home`/`End`/`Enter`/`Esc` 全键盘导航与中英文/拼音模糊检索。
  - 汇总受 RBAC `allowedViews` 约束的 20 个控制台页面直达、已注册应用原生入口（新标签页安全打开）、分布式节点与模型资产快速检索，以及语言/主题切换、刷新数据、触发服务巡检、CSS 安全模式（`?safe-css=1`）和退出登录等快捷操作。
- 新增 **审计日志多条件搜索、分页与安全导出（`/audit`）**：
  - 扩展 `observability.py`：在保持 `GET /api/v1/audit`（数组返回）向后兼容的同时支持 `actor`/`action_prefix`/`outcome`/`q`/`since`/`until`/`limit`/`offset` 过滤参数；新增 `GET /api/v1/audit/search`（返回 `{ total, limit, offset, items }` 分页响应）与 `GET /api/v1/audit/export?format=csv|json`（最多导出 10,000 条、带 `Content-Disposition: attachment`、`Cache-Control: no-store`、`X-Content-Type-Options: nosniff`，对 CSV 单元格中的 `=`/`+`/`-`/`@`/`\t`/`\r` 公式注入前缀进行安全中和，并写入 `audit.export` 审计记录）。
  - 新增中英双语 `/audit` 控制台组件 `apps/web/src/audit.tsx`，支持关键词搜索、操作者/动作分组/结果/时间范围多条件筛选、一键重置、CSV/JSON 导出、分页计数与行展开完整时间戳。
- 新增 **Web 端用户 / 会话治理与 TOTP MFA（`/security`）**：
  - 通过 Alembic `0023` 可逆迁移新增 `user_mfa` 表（加密 TOTP 密钥与一次性恢复码 SHA-256 摘要，并接入 `/api/v1/health` 与 `rotate_secrets` 主密钥轮换）及 `login_session_meta` 表（关联记录 `created_at`/`last_seen_at`/`user_agent`/`client_ip` 会话元数据，保持旧版 `login_sessions` 结构完全兼容）。
  - 新增纯 Python 标准库 RFC 6238 TOTP 模块（`totp.py`，160-bit Base32 密钥、`±1` 窗口常量时间校验、`otpauth://` URI 与 8 个一次性恢复码）与 `security_api.py`：提供本地用户管理（`/api/v1/users` 创建/角色调整/启停与最后一个活跃管理员防自锁保护、`/api/v1/users/{id}/reset-mfa` 管理员重置 MFA）、活跃会话治理（`/api/v1/sessions` 查看与强制吊销）、自助改密（`/api/v1/auth/password` 自动吊销其他会话）及 MFA 配置/验证启用/停用接口（`/api/v1/auth/mfa/*`）。
  - 扩展 `/api/v1/auth/login` 支持多本地账户与二步验证挑战（`401 mfa_required` / `invalid_mfa_code`，支持 TOTP 验证码或一次性恢复码消费）；前端新增中英双语 `/security` 控制台页面与登录页条件式动态验证码输入框。
- 新增 **应用目录扩展（AI 模板 + 自定义 YAML 导入）与密钥库联动**：
  - 在 `catalog/templates/` 新增 6 个 `@sha256:` 摘要锁定的 AI/基础设施应用模板：`vLLM`、`n8n`、`Qdrant`、`Speaches`、`Kokoro TTS` 与 `SearXNG`（内置模板增至 16 个），并在 `catalog.py` 支持声明式敏感环境变量（`secret: true`）。
  - 通过 Alembic `0022` 可逆迁移新增 `custom_catalog_templates` 表并接入 `/api/v1/health` 就绪检查；新增 `POST /api/v1/catalog/custom` 与 `DELETE /api/v1/catalog/custom/{template_id}` 管理员接口，内置严格安全校验（64 KiB 上限、仅允许 `@sha256:` 锁定镜像、`extra="forbid"` 阻断特权/宿主机绑定、禁止 `docker.sock` 与路径穿越、禁止覆盖内置模板、要求 `https://` 文档链接）并写入 `catalog.custom.import`/`delete` 审计日志。
  - 实现部署参数与密码管理器（`ApplicationPassword`）的 `secret:<password_id>` 联动：拒绝向敏感环境变量传入明文；Compose 预览与数据库计划仅保留 `${NEXUS_SECRET_<KEY>}` 占位符与绑定 ID，不暴露明文；`DeploymentWorker` 在容器启动瞬间经 `password_vault` 解密写入一次性受限临时 `.env` 文件注入容器，随后自动销毁。
  - 升级 `/catalog` 前端控制台（中英双语）：新增分类筛选栏、自定义 YAML 模板导入面板与一键示例模板、自定义模板徽章与删除操作，以及敏感环境变量的密钥库下拉选择器。
- 新增 **异构 GPU 遥测（AMD ROCm / Intel Arc）与 Agent 版本管理**：
  - 扩展 Go Agent（`apps/agent/gpu.go`、`apps/agent/gpu_test.go`）：在 NVIDIA NVML 与 Apple Silicon 之外，新增 AMD ROCm（`rocm-smi` JSON 输出，后端 `rocm`）与 Intel Arc（`xpu-smi discovery -j`，后端 `intel`）只读遥测采集与单元测试。
  - 扩展节点协议（`node_protocol.py`）与节点管理接口（`nodes_api.py`）：支持 `cuda`/`metal`/`rocm`/`intel` 四种异构 GPU 后端；`/api/v1/nodes` 返回控制平面推荐版本 `recommended_agent_version` 以及各节点的 `agent_version`、`version_outdated` 语义化版本落后标识与 `missing_capabilities` 缺失能力列表。
  - 升级 `/nodes` 与 `/gpu` 控制台界面（中英双语）：节点卡片展示 Agent 版本徽章、版本落后升级提醒与缺失能力告警，GPU 视图按友好标签展示 `NVIDIA CUDA` / `Apple Metal` / `AMD ROCm` / `Intel Arc`。
- 新增 **主机与 GPU 历史时序曲线（`metric_samples`）**：
  - 通过 Alembic `0021` 可逆迁移新增 `metric_samples` 表（按 `scope` 与 `sampled_at` 建立复合索引，保留 7 天自动清理），并接入 `/api/v1/health` 就绪检查。
  - 在 `monitor.py` 后台巡检、`observability.py`（`/api/v1/system/status`）与 `agent_gateway.py` 心跳中按 30 秒节流自动写入控制平面主机（`host`）、远程节点（`node:<id>`）及 GPU（`gpu:<node_id>:<gpu_id>`）时序采样点。
  - 新增 `metrics_api.py`（`GET /api/v1/metrics/scopes` 与 `GET /api/v1/metrics/history?scope=...&window=1h|24h|7d`，超过 120 点自动降采样聚合）以及前端响应式 SVG 趋势图组件 `metric_charts.tsx`，在总览页（`/`）展示主机与节点资源历史曲线，在 GPU 页（`/gpu`）展示 GPU 利用率/显存/温度历史曲线。
- 新增 **容器实时流式日志（SSE）与资源占用监控（Stats）**：
  - 扩展本地 Docker 适配器（`adapters/docker.py`）与应用接口（`applications.py`）：新增 `GET /api/v1/apps/{app_id}/stats`（解析运行中受控容器的 CPU%、扣除缓存后的实际内存占用与上限、网络收发与块 I/O、PIDs）以及 `GET /api/v1/apps/{app_id}/logs/stream`（鉴权并复核 `io.nexus.managed=true` 标签、支持字节与时长上限的 SSE 实时日志流，写入 `app.logs.stream` 审计日志）。
  - 扩展 Go Agent（`apps/agent/docker.go`、`apps/agent/protocol.go`）与节点协议（`node_protocol.py`）：以受控并发为运行中远程受控容器采集并随心跳上报 `stats`（CPU%、内存、网络收发与 PIDs）。
  - 升级 `/applications` 与 `/nodes` 前端控制台：实时展示本地与远程运行中容器的 CPU/内存/网络占用，并在日志面板支持 SSE 实时跟踪开关、关键词过滤高亮与 `.log` 日志文件下载。
- 新增 **统一 MCP Server 注册、健康检查与受控网关（`/mcp`）**：
  - 通过 Alembic `0020` 可逆迁移新增 `mcp_servers`（传输协议 `streamable_http`/`sse`、白名单端点地址、可选加密认证请求头、协议版本/服务端信息/工具目录快照与探测延迟）及 `mcp_clients`（按应用签发 `nxm_` 令牌哈希与授权服务器白名单），并接入 `/api/v1/health` 就绪检查、主密钥轮换（`rotate_secrets`）与加密备份恢复隔离（`backup` 恢复时自动吊销活跃 MCP 客户端令牌）。
  - 新增 `NEXUS_MCP_TARGETS` 显式目标白名单配置、`adapters/mcp.py`（禁用重定向、支持 Streamable HTTP JSON/SSE 响应解析与 SSE GET 回退的 `initialize` + `tools/list` 探测与 JSON-RPC 转发）以及 `mcp_api.py`（`/api/v1/mcp/servers/*`、`/api/v1/mcp/clients/*` 管理接口与 `POST /mcp/v1/{server_id}` 受控网关代理）。
  - 新增中英双语 `/mcp` MCP 网关控制台页面，支持白名单提示、MCP 服务器注册/编辑/探测与可展开工具清单预览、按应用签发隔离令牌并一键复制 `mcpServers` JSON 配置片段与吊销/删除管理。
- 新增 **多机本地模型资产清点（`/models`）**：
  - 扩展 Go Agent（`apps/agent/models.go`）：新增 `--model-dirs` / `NEXUS_AGENT_MODEL_DIRS` 显式只读白名单目录扫描，安全过滤 `.gguf`/`.safetensors`/`.ckpt`/`.pt`/`.bin`/`.onnx` 模型文件、拒绝符号链接越界与路径穿越，自动分类（`llm`/`checkpoint`/`lora`/`vae`/`embedding`/`controlnet`/`onnx`/`other`）并计算前 64 KiB + 文件大小 SHA-256 指纹，经由心跳周期性上报（不泄露宿主机绝对路径）。
  - 通过 Alembic `0019` 可逆迁移新增 `model_assets` 表，并在控制平面新增 `NEXUS_MODEL_DIRS` 本机只读目录扫描与 `models_api.py`（`GET /api/v1/models/inventory` 跨节点聚合/空间分布/跨机重复组与可回收副本统计、`POST /api/v1/models/rescan` 管理员触发重扫与审计）。
  - 新增中英双语 `/models` 模型资产控制台页面，支持按节点/分类/关键词/仅重复筛选，展示节点与分类磁盘占用及跨机重复副本标记。
- 新增 **ComfyUI 参数化工作流表单与作品画廊（`/workflows`）**：
  - 通过 Alembic `0018` 可逆迁移在 `comfy_workflows` 表新增 `parameter_schema`（参数映射定义：键、标签、节点 ID、输入字段、类型 `text`/`textarea`/`int`/`float`/`bool`/`select`、默认值、数值范围与下拉选项），并在 `comfy_runs` 表新增 `parameters`（运行参数快照）。
  - 在 `adapters/comfyui.py` 新增严格的参数校验与安全深拷贝注入逻辑（禁止绑定节点连线 `[node_id, slot]`、拒绝未知参数与越界/非法类型），并在 `comfy_worker.py` 提交至上游 `/prompt` 前自动注入已验证参数。
  - 新增 `PUT /api/v1/ai/comfy/workflows/{identity}`（更新工作流参数表）与 `GET /api/v1/ai/comfy/gallery`（按工作流与关键词筛选分页返回已完成作品及其参数快照）。
  - 升级中英双语 `/workflows` 页面：支持一键从工作流 JSON 自动提取节点标量参数、可视化参数表单编辑器、提交时动态类型表单渲染、响应式作品画廊与灯箱大图预览，以及一键「复现参数」回填运行表单。
- 新增 **Web 端备份管理与定时自动备份（`/backups`）**：
  - 通过 Alembic `0017` 可逆迁移新增 `backup_schedules`（定时执行间隔、本地保留份数、可选 WebDAV/OpenList/HTTP PUT 远程同步目标与加密凭据）及 `backup_records`（归档元数据、SHA-256、数据库版本、校验状态与同步状态），并接入 `/api/v1/health` 就绪检查与主密钥轮换（`rotate_secrets`）。
  - 新增 `adapters/backup_storage.py` 加密归档远程上传适配器（强制校验 `NEXUS_BACKUP_TARGETS` 白名单、禁用重定向与代理、支持 Basic/Bearer 认证且不泄露凭据）。
  - 新增 `backups_api.py`（`/api/v1/backups/*`）与后台定时备份线程：支持一键在线 AES-256-GCM 加密备份、归档完整性校验、受控下载、过期保留清理与 `backup_failed` 告警联动。
  - 新增中英双语 `/backups` 管理员控制台页面。
- 新增 **AI 网关配额、费用统计与模型回退（Fallback）**：
  - 通过 Alembic `0016` 可逆迁移扩展 `ai_models`（每百万输入/输出 Token 单价与回退模型别名列表）、`ai_client_keys`（日/月 Token 配额与日/月 USD 费用预算上限）以及 `ai_usage`（实际服务模型 `served_model`、回退标记 `fallback_used` 与估算费用 `estimated_cost_usd`）。
  - `/llm/v1/chat/completions` 新增日/月配额与预算前置拦截（超限返回 `429 ai_quota_exceeded` 或 `402 ai_budget_exceeded`）以及主模型失败时的自动回退链路（同时覆盖普通与 SSE 流式响应，响应头返回 `X-Nexus-Served-Model` / `X-Nexus-Fallback-Used`，按实际服务模型单价核算费用）。
  - 新增 `PUT /api/v1/ai/models/{id}`、`PUT /api/v1/ai/keys/{id}` 与 `GET /api/v1/ai/usage/trends?window=24h|7d|30d` 接口；升级 `/ai-gateway` 前端界面，支持模型单价与回退链路配置、应用密钥配额进度条及费用/用量 SVG 趋势图。
- 新增 **Ollama 原生管理适配器与 GPU 计算执行器（`/ollama`）**：
  - 通过 Alembic `0015` 可逆迁移新增 `ollama_instances`（含加密可选 Bearer 令牌与默认 `keep_alive`）及 `ollama_pulls` 拉取历史表，并接入 `/api/v1/health` 就绪检查、主密钥轮换（`rotate_secrets`）与加密备份恢复隔离（`backup`）。
  - 新增 `adapters/ollama.py` 官方 REST API 适配器（`/api/version`、`/api/tags`、`/api/ps`、`/api/generate` `keep_alive` 加载与 `keep_alive=0` 卸载、`/api/pull`、`/api/delete`，严格校验 `NEXUS_AI_TARGETS` 白名单与禁用重定向）与 `OllamaRouter` 异步计算执行器。
  - 在 GPU 调度器（`NEXUS_GPU_EXECUTORS`）中支持 `kind: "ollama"` 一等执行器，统一纳入任务优先级排队、设备排他租约与闲置/显存压力卸载。
  - 新增 `/api/v1/ai/ollama/*` 控制接口与中英双语 `/ollama` 控制台页面，支持多实例管理、显存驻留查看、加载/卸载、远程拉取/删除模型与一键同步至 LiteLLM 模型网关。
- 新增 **告警规则与通知中心（`/alerts`）**：
  - 通过 Alembic `0014` 可逆迁移新增 `alert_channels`（加密凭据纳入主密钥轮换与加密备份）、`alert_rules` 与 `alert_deliveries` 表，并接入 `/api/v1/health` 就绪检查。
  - 新增 `adapters/notifications.py` 外发通知适配器（支持 Webhook HMAC/Bearer、Telegram、Discord、飞书、钉钉、Bark 与 SMTP，强制校验 `NEXUS_ALERT_TARGETS` / `NEXUS_ALERT_SMTP_HOSTS` 白名单并禁用重定向）。
  - 新增 `alerts.py` 规则评估与防风暴引擎（支持服务连续探活失败/恢复、节点离线、宿主机 CPU/内存/磁盘阈值、GPU 温度/显存阈值、目录部署失败与备份失败事件；内置冷却期去重，并与节点维护模式联动自动静默）。
  - 新增 `/api/v1/alerts/*` 管理接口与中英双语 `/alerts` 控制台页面，支持渠道/规则 CRUD、一键测试推送、手动评估与投递历史追踪。
- 新增 **CSS 自定义界面功能（`/appearance`）**：
  - 通过 Alembic `0013` 可逆迁移新增 `ui_appearance` 持久化表（随加密备份一并保存与恢复），并接入 `/api/v1/health` 数据库就绪检查。
  - 新增 `/api/v1/appearance` 管理员配置与重置接口（记录 `appearance.update` / `appearance.reset` 审计日志）及同源样式表输出 `/api/v1/appearance/custom.css`（`text/css; charset=utf-8`、`X-Content-Type-Options: nosniff`、`Cache-Control: no-store`）。
  - 服务端内置安全校验器（支持 CSS 注释剥离与转义解码）：限制 64 KiB 上限，禁止 `@import`、外部 `url()` / `image-set()`、SVG/HTML Data URI、`expression()`、`behavior:`、`-moz-binding`、`javascript:` 及 `</style`。
  - 前端新增 **界面自定义** 控制台页面（中英双语），提供 5 套内置主题预设（默认翡翠绿、深海钴蓝、琥珀终端、北欧极简、紧凑运维）、快捷视觉变量生成器（强调色、背景/面板/侧栏配色、圆角、侧栏宽度、字体）、带实时诊断与 `.css` 导入/导出的代码编辑器、基于 Constructable Stylesheets 的实时预览与组件效果沙盒、可用变量/片段速查表，以及 `?safe-css=1` 安全恢复模式；完全兼容生产环境严格 `Content-Security-Policy: default-src 'self'`。
- 更新 Nexus 品牌图标与网页 Favicon：在 Web 控制台登录页与侧边栏品牌区替换官方图标（`apps/web/src/assets/nexus-logo.png`），补充多尺寸 Favicon、Apple Touch Icon 与 Web App Manifest（`apps/web/public/`、`apps/web/index.html`），并同步更新中英文 GitHub README 顶部图标展示（`docs/assets/nexus-logo.png`）。
- 新增 **节点维护 / 暂停调度模式与远程容器暂停/恢复**：
  - 通过 Alembic `0012` 可逆迁移在 `remote_nodes` 表新增 `maintenance_at` 与 `maintenance_reason` 字段（与 `online`/`offline`/`revoked` 状态正交，维护期间保留心跳与遥测）。
  - 新增 `PUT /api/v1/nodes/{identity}/maintenance` 接口与调度器排空逻辑（`compute_scheduler.py`）：默认**优雅排空**（阻止新任务调度至维护节点、立即将尚未启动的 `reserved` 任务退回队列并标记 `node_maintenance`、放行运行中任务自然完成与 `model_unload` 释放显存）；支持管理员可选**强制排空**（一键取消节点上运行中的计算任务，和/或为 Nexus 托管的已加载模型排入高优先级卸载任务），并写入审计日志（`node.maintenance.enter` / `drain` / `exit`）。
  - 扩展 Go Node Agent（`apps/agent/docker.go`）与节点协议（`node_protocol.py`、`nodes_api.py`），支持远程托管 Docker 容器的 `pause` / `unpause`（复用 `lifecycle` 权限、仅对 `stop`/`restart` 附加 `?t=5`、服务端前置校验容器运行/暂停状态）。
  - 更新 Web 控制台（`/nodes` 与 `/compute`）：展示节点维护/排空状态徽章、排空进度（活跃任务数与托管已加载模型数）、维护原因与强制排空选项，为远程容器提供按状态切换的暂停/恢复按钮，并在 GPU 视图标注维护中的设备、执行器与 `node_maintenance` 阻塞原因。
- 新增 **LM Studio 高级管理模块**（`/lmstudio`）：
  - 新增 `adapters/lmstudio.py` 官方 REST API 适配器与 `LmStudioRouter` 计算路由，自动协商 LM Studio 0.4+ 原生 v1 API（`/api/v1/models`、`load`、`unload`、`download`、`download/status`、`chat`）并向下兼容 v0 / OpenAI 兼容接口与能力声明。
  - 通过 Alembic `0011` 可逆迁移新增 `lmstudio_instances`（含加密 API 令牌与默认加载预设）与 `lmstudio_downloads`（持久化下载任务与实时进度），并接入主密钥轮换（`rotate_secrets`）与加密备份恢复隔离（`backup`）。
  - 新增 `/api/v1/ai/lmstudio/*` 控制接口与前端控制台，支持多实例管理、默认加载预设、模型清单筛选与丰富元数据展示（量化/架构/格式/视觉/工具能力）、参数化模型加载（上下文长度、批大小、Flash Attention、KV 缓存卸载到 GPU、MoE 专家数）与按 `instance_id` 卸载、远程模型下载实时进度条、支持有状态会话线程（`previous_response_id`）/ 推理强度（`reasoning`）/ MCP 插件集成与速度遥测（tok/s、TTFT、Token 细分）的原生推理测速工作台，以及一键同步模型到 LiteLLM 统一网关。
  - 在模型网关中新增一等 `lmstudio` 服务商类型，并在 GPU 调度器（`NEXUS_GPU_EXECUTORS`）中支持 `kind: "lmstudio"` 执行器与闲置/显存压力卸载。
- 新增原生可视化运行状态监控界面（`/status`）：后端通过 Alembic `0010` 迁移新增 `service_heartbeats` 历史心跳与响应耗时表、后台定时巡检工作线程（可配置 `NEXUS_MONITOR_INTERVAL_SECONDS` / `NEXUS_MONITOR_RETENTION_DAYS`）及 `/api/v1/monitors` 状态聚合与手动巡检接口；前端提供类 Uptime Kuma 的全局状态横幅、48 格交互式心跳条、多时间窗口（1h / 24h / 7d / 30d）可用率与 P95 延迟统计、SVG 响应耗时趋势图及异常中断时间线。
- 新增管理员密码管理器，支持保存、搜索、查看、复制、更新和删除应用登录密码。数据库加密保存密码，查看操作进入审计日志。已在 macOS arm64 的 Docker Desktop 中升级现有数据库，并用 Chromium 验证上述流程。
- 目录预检查识别 Docker Desktop 为未发布端口的容器返回的 `Ports: null`。
- 生产冒烟测试从容器读取首个 Agent 的进程号，消除对启动日志时序的依赖。
- 将 `tests/integration/smoke_catalog.py` 与 `tests/integration/smoke_nodes.py` 的临时测试夹具挂载改为一次性 Docker 命名卷 + 标准输入 `tar` 流注入，消除 Windows Docker Desktop (`docker-vmm`) 宿主机目录共享弹窗阻断，实机通过 Phase 1 / Phase 2 / Phase 5（Windows 原生 Agent + Linux 容器 Agent）全链路验收。
- 修复 `tests/integration/smoke_catalog.py` 在 Windows 下硬编码 `/tmp` 临时目录导致的 `FileNotFoundError`，补齐集成冒烟脚本的显式 UTF-8 编码，并在 `deployment_engine.py` 中补充 Windows 用户级 Docker Desktop CLI 探测路径。
- 修复 Windows 原生运行兼容性：`observability.py` 磁盘监测路径转为字符串、`network_services.py` 关闭临时文件句柄后再原子替换、`backup.py` 适配 Windows 可写句柄 `fsync` 与跳过 POSIX 目录 `fsync`、`node_tls.py` 使用二进制模式写出 LF PEM 证书，并补齐文件与子进程显式 UTF-8 编码及 Windows Docker CLI 探测路径。
- 新增 `.gitattributes` 统一仓库 LF 换行符，为 `export_openapi.py` 增加 `--output` UTF-8 LF 写出参数以保证 `npm run contracts:generate` 与 Prettier 校验在 Windows 下一致。
- GitHub Actions 新增 `windows-quality` 跨平台质量检查任务，并在双语 README 中补充 Windows 原生开发说明。
- 显存或内存不足导致计算任务排队时，主动为同一设备上的空闲自有模型排入高优先级官方卸载任务（仍要求路由确认空闲，不终止未知进程）。
- 补全 Phase 6 计算调度与 OIDC 错误码的中英文映射。
- 修正 Node Agent Docker `start` 操作不再附带多余的 `?t=5` 查询参数。

## v1.0.0 · 2026-12-04

- 增加 HTTPS 生产配置、OIDC Authorization Code + PKCE 登录、四种角色及计算任务的逐账户访问控制。
- 支持文件注入生产密钥、供应商密钥加密轮换、加密在线备份、写入新卷的恢复和旧会话撤销。
- 管理 API 限流并返回重试时间。CI 增加语言依赖审计与真实 Keycloak、节点负载及 Docker 恢复演练。

- 新增 NVIDIA GPU 和 Apple 统一内存报告，持久化 GPU 遥测、优先级任务、资源分配与执行结果。
- 支持 llama.cpp 模型加载和闲置卸载、推理与嵌入，以及 ComfyUI 工作流调度和逐任务取消。

- 添加 Go Node Agent、独立 TLS 网关、一次性邀请与按节点签名的心跳。
- 新增节点监控、分组标签、Docker 容器远程启停与日志，以及离线恢复。

- 修复中文界面丢失 Phase 2–4 详细 API 错误反馈的问题，补充完整错误码翻译并保留服务端详细错误说明。
- 支持已绑定模型的 AI 服务商原地密钥轮换（先注册后清理零停机同步 LiteLLM），并在模型连接测试中复核当前 AI 地址白名单。
- 支持通过 `NEXUS_ALLOWED_HOSTS` 扩展 `TrustedHostMiddleware` 受信主机，以兼容 Caddy 自定义域名反代。
- 修复目录部署入队未立即唤醒后台工作线程以及网络配置文件缺失导致 500 的边界异常；新增 ComfyUI 实例与工作流删除入口。
- 前端新增 URL 路径同步（支持刷新保持页面与浏览器前进/后退）、总览应用状态摘要卡，以及手动语言（English / 简体中文）与主题（跟随系统 / 浅色 / 深色）切换。
- 扩充单元、集成与 Playwright E2E 测试，覆盖网络管理 API、登录与网关限流（429）、ComfyUI WebSocket 票据安全与实例/工作流管理，以及 Phase 3–4 控制台页面回归。
- 补全 `.env.example` 与 `README.md` 中的 Phase 3–4 配置说明，并移除 Compose 验收脚本中不兼容 Compose v2 的 `--quiet-build` 参数。

- 添加 Caddy 域名、路径、TLS 与 CIDR 访问控制，以及 Mihomo 和 sing-box 的应用出站分配。
- 支持网络配置差异、原生组件校验、加载后探测与失败回滚。

- 接入 LiteLLM 模型网关，新增供应商与模型管理、连接测试、独立的应用密钥及 Token 用量。
- 接入 ComfyUI 工作流提交、WebSocket 进度、运行历史与图片查看和下载。
- 提供 SillyTavern、Open WebUI、code-server 的 Compose 配置与 Docker Desktop 验收脚本。

- 添加十种固定镜像应用模板、Compose 预览、端口和资源预检，以及可追踪的部署操作。
- 支持数据卷副本更新、失败回退、保留数据后恢复和明确确认的数据删除。

- 加入本地管理员、持久化会话、系统资源与应用管理控制台。
- 支持外部服务健康检查和 Docker 容器注册、启停、重启、日志、原生入口及审计。
- 添加可选的 Docker socket 叠加配置，使用独立测试容器验证授权范围和配置持久化。

- 建立 React 控制台、FastAPI 控制平面和共享 OpenAPI 契约。
- 提供 SQLite 迁移和内置角色目录。健康检查查询迁移后的数据库。
- 添加本地 Compose 开发环境、CI、pytest 和 Playwright 验证。
