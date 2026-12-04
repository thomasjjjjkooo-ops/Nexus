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
