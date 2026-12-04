# 基础安全模型

## 单机运行边界

- 原生开发服务监听 `127.0.0.1`。Compose 将 Web 和 API 端口发布到宿主机的 `127.0.0.1`。
- 浏览器通过 Vite 访问同源 API。API 接受本地访问和 Compose 内部 API 服务名，跨源访问默认关闭。
- Compose 使用非 root 用户、丢弃 Linux capabilities，并开启 `no-new-privileges`。默认 API 挂载自己的 SQLite 命名卷。健康检查与 OpenAPI 文档开放给本地访问，其他管理接口需要管理员会话。
- 开发环境使用本地回环 HTTP。后续在受信 HTTPS 入口部署时，将 `NEXUS_SECURE_COOKIES` 设为 `1`，并在相应部署环境配置代理、可信主机和访问控制。

## 身份与权限设计

首次迁移写入四个稳定的角色标识。当前可以通过本地 CLI 一次性初始化管理员。其余角色用于后续授权策略。

| 标识            | 计划授权范围                       |
| --------------- | ---------------------------------- |
| `administrator` | 系统配置、账户和显式授权的敏感操作 |
| `operator`      | 已获授权的节点和服务的运维操作     |
| `developer`     | 已分配的模型、工作流和开发空间     |
| `viewer`        | 已授权资源的只读状态               |

管理员密码在 SQLite 中保存为 Argon2id 哈希。会话令牌通过同源 `HttpOnly`、`SameSite=Strict` Cookie 传输，数据库仅保存令牌摘要。会话有效期为八小时，退出时撤销。登录使用每个 API 进程每分钟八次尝试的本地限速。修改和登录操作要求自定义 `X-Nexus-Request: 1` 头，浏览器跨源请求不获授权。 [Argon2 API](https://argon2-cffi.readthedocs.io/en/stable/api.html)

## Docker 管理边界

Docker Socket 是高权限入口，显式启用的 Compose 叠加文件会把本地 socket 提供给 API 进程。只读挂载限制对 socket 文件的写入，进程仍可通过 socket 调用 Engine 的有副作用方法。请在自身可信的本地环境使用此模式。

注册、日志读取和生命周期操作都会检查容器的完整 ID 与 `io.nexus.managed=true` 标签。应用目录可在显式确认后运行固定镜像，并为独立 Compose 项目设置部署归属标签。应用模板不挂载 Docker socket 或宿主机路径。原生界面链接由浏览器打开，应用配置里的健康检查地址只允许访问部署者明确配置的完整 URL。探测禁用环境代理和 HTTP 重定向。 [Docker daemon socket 保护](https://docs.docker.com/engine/security/protect-access/)

审计记录保留初始化、登录结果、应用配置变更、日志读取和生命周期操作。生命周期请求先持久化待确认事件，随后写入结果。容器日志按请求读取并限制输出大小。

## AI 服务边界

- 管理员配置 LiteLLM 与 ComfyUI。自定义供应商与 ComfyUI 的基础地址必须匹配部署者的完整地址允许列表。LiteLLM 管理接口仅通过内部 Docker 网络访问。
- 应用凭据与管理会话相互独立。网关只接受单独签发的 Bearer 应用密钥，每个密钥每分钟最多发起 60 个模型请求。令牌用量记录只包含应用、模型、时间和计数。供应商密钥加密保存在 SQLite，应用密钥只保存摘要。
- ComfyUI 实时事件使用管理员会话和短期票据。票据通过 WebSocket 首条消息传输。结果读取只接受该任务历史列出的图像路径与受支持的图片类型。

## 网络管理边界

- Caddy 管理接口只监听 Caddy 容器内的回环地址。Nexus 只操作同 Compose 项目内、服务名和专用授权标签均匹配的网络组件。Mihomo 与 sing-box 的应用代理监听端口仅在 Docker 网络内使用。
- 入站目标、代理节点端点及探测地址由部署者显式配置。CIDR 规则匹配连接来源地址。应用出站使用代理环境变量，控制台与管理 API 继续使用自己的监听端口。
- 配置变更要求管理员会话、写入请求头、有效版本及明确应用。代理凭据由部署者提供，候选差异会隐藏用户名与密码。
