# 基础安全模型

## 单机运行边界

- 原生开发服务监听 `127.0.0.1`。Compose 将 Web 和 API 端口发布到宿主机的 `127.0.0.1`。
- 浏览器通过 Vite 访问同源 API。API 接受本地访问和 Compose 内部 API 服务名，跨源访问默认关闭。
- Compose 使用非 root 用户、丢弃 Linux capabilities，并开启 `no-new-privileges`。默认 API 挂载自己的 SQLite 命名卷。开发模式开放健康检查与 OpenAPI 文档。管理接口根据控制台会话权限授权。
- 开发环境使用本地回环 HTTP。生产部署在同源 HTTPS 入口使用安全 Cookie 和静态控制台。 [生产部署指南](../deployment/production.md)

## 身份与权限设计

首次迁移写入四个角色。部署者在本机初始化紧急管理员，并通过受控 CLI 管理 OIDC 账户。

| 标识            | 授权范围                         |
| --------------- | -------------------------------- |
| `administrator` | 系统、账户和高权限操作           |
| `operator`      | 已注册应用的启停、重启和资源状态 |
| `developer`     | 资源状态、自己的计算任务与结果   |
| `viewer`        | 系统、节点和应用的只读状态       |

本地密码使用 Argon2id。控制台会话通过 `HttpOnly`、`SameSite=Strict` Cookie 传输，数据库仅保存令牌摘要及会话元数据（创建时间、最近活跃时间、客户端 IP 与 User-Agent），用户与管理员均可在 `/security` 查看并强制吊销活跃会话（会话 ID 为不可逆摘要前缀，永不暴露原始令牌或哈希）。本地账户支持 RFC 6238 TOTP 双因素认证（密钥经 `ai_vault` 加密持久化并纳入 `rotate_secrets` 主密钥轮换，8 个一次性恢复码仅保存 SHA-256 摘要并在使用后立即销毁）；管理员可创建/启停/调整本地账户角色或重置失联账号的 MFA，服务端禁止停用或降级最后一个活跃管理员；用户修改自身密码会自动吊销其他活跃会话。生产 Cookie 增加 `Secure`。OIDC 使用授权码、S256 PKCE、浏览器绑定的一次性 state、nonce 和签名 ID Token，账户使用 `issuer + sub` 绑定。角色变化或停用撤销已有会话。写入需要自定义 `X-Nexus-Request: 1` 请求头，跨源请求不获授权。API 按连接来源及账户限流，登录、节点注册和模型请求有单独额度。 [OpenID Connect Core](https://openid.net/specs/openid-connect-core-1_0.html)

通用应用登录网关（`/__nexus_auth/*` 与 `/api/v1/app-auth/*`）为 ComfyUI、Qdrant、SearXNG 等缺少原生登录界面的应用提供前置账号密码与 TOTP MFA 登录保护。应用登录会话（`nexus_portal_session`，`HttpOnly`、`SameSite=Lax`、`Path=/`，在 HTTPS 或生产模式下启用 `Secure`）独立持久化在 `app_auth_sessions` 表中并绑定签发时的 `Host`，与控制平面 `login_sessions` 严格权限隔离（应用会话令牌永不可用于访问 `/api/v1/*` 管理接口）；登录与退出表单通过双提交 CSRF Cookie（`nexus_portal_csrf`）校验，`next` 重定向仅接受同源相对路径并阻断开放重定向与循环跳转，登录页采用无内联脚本与无内联样式的严格 CSP（`default-src 'none'; style-src 'self'; frame-ancestors 'none'`）。Caddy 入站 `forward_auth` 会在转发前剥离客户端伪造的 `X-Nexus-User` / `X-Nexus-Role` 头并仅在验证通过后注入服务端签发头；停用用户、变更角色、修改密码、强制吊销会话或加密备份恢复（`quarantine_restored_work`）均会立即撤销所有对应应用会话。

应用会话限定在签发时的应用和主机。切换应用或端口时可能需要重新登录。Caddy 转发给业务应用前会移除 Nexus 控制台、OIDC 和登录门户的 Cookie，并保留业务应用自身的 Cookie。免登录路径仅接受明确的路径前缀和末尾的 `/*`，例如 `/dav/*`。这些路径由上游应用自行认证。

应用密码只对管理员开放。密码管理器在 SQLite 中存储密文，列表只读取应用名、账号和时间。查看密码需要独立的 POST 和写入请求头，响应禁止缓存。创建、修改、查看和删除事件仅记录操作者、条目 ID 和结果。浏览器在 30 秒后或离开页面时收起已显示的密码。

界面自定义 CSS 仅允许管理员修改和重置，写入需要 `X-Nexus-Request: 1` 请求头并记入审计日志。服务端对 CSS 做大小上限（64 KiB）与安全校验，禁止 `@import`、外部 `url()` / `image-set()` 地址、旧版脚本绑定（`expression()`、`behavior`、`-moz-binding`、`javascript:`）以及 `</style` 标签，并解码 CSS 转义序列以防绕过。生效样式经同源 `/api/v1/appearance/custom.css`（`text/css`、`X-Content-Type-Options: nosniff`）加载，编辑期实时预览使用 Constructable Stylesheets（`adoptedStyleSheets`），无需放宽生产环境 `Content-Security-Policy: default-src 'self'`；任意页面附带 `?safe-css=1` 可临时绕过自定义样式以便恢复。

告警通知渠道与规则仅允许管理员创建、编辑、删除、测试发送与触发评估（观察者仅可只读查看脱敏列表与推送历史），写入需携带 `X-Nexus-Request: 1` 并写入审计日志。HTTP(S) 通知渠道目标必须命中部署者显式配置的 `NEXUS_ALERT_TARGETS` 白名单（禁用环境代理与 HTTP 重定向），SMTP 目标必须命中 `NEXUS_ALERT_SMTP_HOSTS` 白名单。Webhook 签名密钥、Telegram Bot 令牌、钉钉访问令牌与 SMTP 密码经加密后保存在 SQLite，参与主密钥轮换（`rotate_secrets`）与加密备份，不返回明文且不写入日志或错误详情。节点处于维护模式时，启用静默策略的规则会自动拦截外发通知并记录 `suppressed` 投递历史。

旧版钉钉渠道可能仍有明文 `access_token`。配置加密密钥后重新保存该渠道或执行[密钥轮换](../deployment/production.md#密钥文件和轮换)，将令牌转为密文。管理员可见的完整 Webhook URL 仍可能包含敏感路径，分享诊断信息前请先脱敏。SMTP 的 TLS 和 STARTTLS 连接会校验证书和主机名。

通用 Webhook 和 Discord 接受 HTTP 2xx 回执。机器人渠道还会校验服务返回的成功标志，具体见 [Telegram](https://core.telegram.org/bots/api#making-requests)、[飞书](https://open.feishu.cn/document/client-docs/bot-v3/add-custom-bot?lang=zh-CN)、[钉钉](https://help.aliyun.com/zh/iot-studio/user-guide/dingtalk-chatbot) 和 [Bark](https://github.com/Finb/Bark/blob/master/docs/faq.md)。代转服务必须保留对应的 JSON 回执。SMTP 部分收件人被拒收时，整次投递标为失败，已经接收的地址在重试时可能收到重复邮件。投递成功表示服务端已接受请求，无法保证收件人已读。

Web 端加密备份管理（`/api/v1/backups/*`）仅对管理员开放，所有变更与校验操作需携带 `X-Nexus-Request: 1` 并写入审计日志。归档文件严格限定在部署者配置的 `NEXUS_BACKUP_DIR`（默认数据库同级 `backups/` 目录）下，文件名经过正则校验并防止路径穿越；生成归档时，明文 SQLite 快照暂存在受限的本地临时目录。使用 32 字节 `NEXUS_BACKUP_KEY` 以 AES-256-GCM 加密后才发布归档或上传到远端。定时策略的可选远程同步目标（WebDAV / OpenList / HTTP PUT）必须命中 `NEXUS_BACKUP_TARGETS` 白名单（禁用重定向与环境代理），远程访问凭据经加密保存并参与 `rotate_secrets` 主密钥轮换。

## Docker 管理边界

Docker Socket 是高权限入口，显式启用的 Compose 叠加文件会把本地 socket 提供给 API 进程。只读挂载限制对 socket 文件的写入，进程仍可通过 socket 调用 Engine 的有副作用方法。请在自身可信的本地环境使用此模式。

注册、日志读取和生命周期操作都会检查容器的完整 ID 与 `io.nexus.managed=true` 标签。应用目录可在显式确认后运行固定镜像，并为独立 Compose 项目设置部署归属标签。应用模板不挂载 Docker socket 或宿主机路径。原生界面链接由浏览器打开，应用配置里的健康检查地址只允许访问部署者明确配置的完整 URL。探测禁用环境代理和 HTTP 重定向。 [Docker daemon socket 保护](https://docs.docker.com/engine/security/protect-access/)

审计记录保留初始化、登录结果、应用配置变更、日志读取和生命周期操作。生命周期请求先持久化待确认事件，随后写入结果。容器日志按请求读取并限制输出大小。

## AI 服务边界

- 管理员配置 LiteLLM、LM Studio、Ollama 与 ComfyUI。自定义供应商、LM Studio、Ollama 与 ComfyUI 的基础地址必须匹配部署者的完整地址允许列表（`NEXUS_AI_ALLOWED_BASES`）。LiteLLM 管理接口仅通过内部 Docker 网络访问。
- LM Studio 与 Ollama 的可选 API / Bearer 令牌加密保存在 SQLite 并参与主密钥轮换；原生推理与测速工作台的审计事件仅记录操作者与模型标识，不落盘提示词或模型输出；备份恢复时自动将进行中的 LM Studio 下载任务与 Ollama 模型拉取任务标记为失败。
- 应用凭据与管理会话相互独立。网关只接受单独签发的 Bearer 应用密钥，每个密钥每分钟最多发起 60 个模型请求，并支持按密钥设置日/月 Token 配额与 USD 费用预算熔断（超限返回 `429 ai_quota_exceeded` 或 `402 ai_budget_exceeded`）。模型回退链路仅允许路由到已注册且符合 `NEXUS_AI_ALLOWED_BASES` 白名单的备选模型，禁止自引用。令牌用量与费用记录只包含应用、模型、时间、计数与估算费用，不记录提示词与回复。供应商密钥加密保存在 SQLite，应用密钥只保存摘要。
- ComfyUI 实时事件使用管理员会话和短期票据。票据通过 WebSocket 首条消息传输。工作流参数映射在服务端严格校验目标节点与输入字段，禁止绑定节点连线（`[node_id, slot]`），提交运行时对未知参数、非法类型与超范围数值返回 `422 comfy_invalid_parameter`。结果与作品画廊读取只接受该任务历史列出的图像路径与受支持的图片类型。

## 网络管理边界

- Caddy 管理接口只监听 Caddy 容器内的回环地址。Nexus 只操作同 Compose 项目内、服务名和专用授权标签均匹配的网络组件。Mihomo 与 sing-box 的应用代理监听端口仅在 Docker 网络内使用。
- 入站目标、代理节点端点及探测地址由部署者显式配置。CIDR 规则匹配连接来源地址。应用出站使用代理环境变量，控制台与管理 API 继续使用自己的监听端口。
- 配置变更要求管理员会话、写入请求头、有效版本及明确应用。代理凭据由部署者提供，候选差异会隐藏用户名与密码。

## 节点管理边界

- 独立 HTTPS 网关接受注册与心跳。一次性邀请码在数据库中只留摘要。Agent 在本机生成 Ed25519 密钥，并用外部提供的密钥加密身份文件与待上报结果。
- 心跳签名覆盖节点标识、时间、随机数和请求体摘要。过期请求、重放请求和被撤销节点的请求均会拒绝。控制台权限与节点身份独立。
- 只有显式授权的本地 Docker 端点和带 `io.nexus.node-managed=true` 标签的容器可接受节点操作。下发命令使用固定动作与完整容器 ID。远程日志需要单独授权，并在审计中记录请求与结果。
- 本机与远程节点的本地模型资产清点（`NEXUS_MODEL_DIRS` 与 Agent `--model-dirs` / `NEXUS_AGENT_MODEL_DIRS`）均为只读白名单扫描：跳过符号链接、禁止 `..` 与绝对路径穿越、仅上报目录基名与相对路径及前 64 KiB + 文件大小 SHA-256 指纹，不暴露宿主机完整绝对路径，也不提供任何文件写/删接口。

## GPU 调度边界

- 执行器地址、设备绑定和模型允许列表由部署者提供。任务请求只选择预配置的执行器、模型或保存的 ComfyUI 工作流。
- 按设备与执行器保存排他分配。节点或推理结果无法确认时保留资源分配，待后端确认空闲后自动解除。
- 仅对已确认由 Nexus 加载的闲置模型调用后端的卸载接口。ComfyUI 的取消按已知上游任务 ID 发出。GPU 进程信息用于展示。

## MCP 网关边界

- MCP 服务器注册、探测与转发均受 `NEXUS_MCP_TARGETS` 允许列表约束。代理禁止上游重定向，限制单次请求和响应各为 2 MiB，并拒绝覆盖 Host、消息长度、传输编码和 MCP 协议头的认证配置。探测结束后会尝试关闭本次探测创建的会话。 [MCP HTTP 传输和会话管理](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports)
- 请求 ID 只接受字符串或整数。代理按请求 ID 匹配 JSON 或 SSE 中的响应，拒绝同时包含结果和错误的响应，避免把通知或其他请求的内容当作当前结果。 [MCP 消息格式](https://modelcontextprotocol.io/specification/2025-11-25/basic#messages)
- 上游 MCP 认证凭据通过 `ai_vault` 加密持久化并纳入 `rotate_secrets` 主密钥轮换，列表与接口永不回传明文。
- 应用客户端令牌（`nxm_`）仅在签发时展示一次，数据库中仅保存摘要与授权的 `allowed_server_ids` 列表；`/mcp/v1/{server_id}` 严格校验令牌有效性与目标服务器授权范围，加密备份恢复时 `quarantine_restored_work()` 自动吊销所有活跃 MCP 客户端令牌。
