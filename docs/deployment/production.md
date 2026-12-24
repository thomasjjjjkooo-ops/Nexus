# Nexus 上线、升级与恢复

Nexus 采用单实例 API 和 SQLite。Caddy 托管静态控制台，并在同一 HTTPS 入口转发 API、模型网关和 WebSocket。默认只有回环地址上的 HTTPS 端口对宿主机开放。API 容器以 UID 10001 运行，生产模式关闭交互式 API 文档，节点通过独立 HTTPS 网关注册。

```mermaid
flowchart LR
  Browser[浏览器] -->|HTTPS| Edge[Caddy]
  Browser -->|OIDC 登录| IdP[身份提供商]
  Edge -->|内部网络| API[Nexus API]
  API -->|验证与兑换| IdP
  Agent[Node Agent] -->|HTTPS 签名心跳| Gateway[节点网关]
  API --> DB[(SQLite 数据卷)]
  Gateway --> DB
  DB --> Archive[加密备份]
```

## 部署控制平面

使用 Compose 2.24.4 或更新版本。为控制台准备匹配访问域名的 TLS 完整证书链与私钥，并为访问设备配置 DNS 和证书信任。将密钥文件保存在 Git 之外，由系统秘密管理器或受限目录提供。Docker Compose 的 `file` 类型使用宿主机绑定挂载，文件必须允许对应容器 UID 读取。Linux 上可将证书私钥与 Nexus 秘密交给 UID 10001，对 LiteLLM 等共享秘密使用仅相应进程可读取的组或 ACL。源目录应向其他宿主机用户关闭。

```sh
export NEXUS_PUBLIC_HOST=nexus.example.com
export NEXUS_CONSOLE_TLS_CERT=/secure/nexus/console-fullchain.pem
export NEXUS_CONSOLE_TLS_KEY=/secure/nexus/console-key.pem
export NEXUS_HTTPS_PORT=8443

dc() { docker compose -f compose.yaml -f compose.production.yaml "$@"; }
dc config --quiet
dc up --build --wait
dc exec api python -m nexus_server.admin admin
```

打开 `https://nexus.example.com:8443`。使用反代时保留外部 Host 并为外部 TLS 原点配置证书。可通过 `NEXUS_CONSOLE_BIND` 选择明确的管理网地址。Docker Socket 管理仍由单独叠加文件授权。覆盖网络配置或将端口开放到管理网前，请确认相应的访问控制。 [Compose 覆盖规则](https://docs.docker.com/reference/compose-file/merge/) · [Docker Compose secrets](https://docs.docker.com/compose/how-tos/use-secrets/)

控制台同源 API 的请求体上限为 2 MB。登录默认每分钟 8 次，已有管理会话每账户默认 3600 次，每连接来源默认 24000 次，模型推理仍按模型网关应用密钥计数。限流返回 HTTP 429 和 `Retry-After`。前置代理共享连接来源的额度，由实际登录账户额度进一步隔离。直接伪造的转发头不参与限流。当前运行方式使用单个 API 进程，进程重启会重置该进程的管理 API 和登录计数。

## OIDC 与角色

在身份提供商注册机密客户端，启用 Authorization Code、PKCE S256、`client_secret_basic` 和 RS256，登记完整回调 URI `https://nexus.example.com:8443/api/v1/auth/oidc/callback`。Discovery、授权、令牌和 JWKS 必须使用相同 HTTPS 原点，ID Token 的受众必须是 Nexus 客户端。使用私有 CA 时将 CA PEM 单独挂载，并把 `NEXUS_OIDC_CA_FILE` 指向容器内路径。应用根据配置使用固定 HTTPS 回调地址。 [OpenID Connect Core](https://openid.net/specs/openid-connect-core-1_0.html#CodeFlowAuth) · [OAuth 2.0 安全最佳实践](https://www.rfc-editor.org/rfc/rfc9700.html)

```sh
export NEXUS_PUBLIC_ORIGIN=https://nexus.example.com:8443
export NEXUS_OIDC_ISSUER=https://auth.example.com/application/o/nexus/
export NEXUS_OIDC_CLIENT_ID=nexus
export NEXUS_OIDC_SECRET_PATH=/secure/nexus/oidc-client-secret

dc() { docker compose -f compose.yaml -f compose.production.yaml -f compose.oidc.yaml "$@"; }
dc up --build --wait
dc exec api python -m nexus_server.accounts enroll alice SUBJECT_FROM_IDP --role developer
dc exec api python -m nexus_server.accounts list
```

使用身份提供商为该客户端签发的准确 `sub`，配对键是 `issuer + sub`。角色由 Nexus 的账户清单授予，用户在身份提供商的邮箱、显示名、组或角色声明不会自动建立绑定。设置密码、MFA 和账号治理使用身份提供商。角色修改、停用和本地恢复密码更新会撤销该账号已签发的 Nexus 会话。Nexus 退出只结束控制台会话。

| 角色     | 授权                                                                                     |
| -------- | ---------------------------------------------------------------------------------------- |
| 管理员   | 系统管理、审计、网络、应用部署、容器日志、节点授权、AI 网关和全部计算任务                |
| 运维人员 | 已注册应用的启停、重启，以及系统、节点和应用状态                                         |
| 开发人员 | 系统、节点和应用状态，提交及取消自己的计算任务，读取自己的结果，选择管理者已保存的工作流 |
| 观察者   | 系统、节点和应用状态                                                                     |

节点和容器仍受独立的原有操作授权校验。早期数据库中的计算任务没有账户归属，保留为管理员可见。密钥、网络配置、存储删除、高优先级计算和模型驻留管理使用管理员权限。账号权限由已有宿主机访问权限的运维人员通过 CLI 管理。

```sh
dc exec api python -m nexus_server.accounts role alice operator
dc exec api python -m nexus_server.accounts disable alice
dc exec api python -m nexus_server.accounts enable alice
dc exec api python -m nexus_server.accounts reset-local
```

## 密钥文件和轮换

生产 AI 使用 `compose.production-ai.yaml` 叠加文件。其 Compose 变量提供四个绝对路径 `NEXUS_LITELLM_KEY_PATH`、`NEXUS_LITELLM_SALT_PATH`、`NEXUS_LITELLM_DB_PASSWORD_PATH`、`NEXUS_AI_KEY_PATH`。每个服务只挂载自己需要的文件。应用网关密钥签发后保留在使用方的秘密存储中。接入第三方客户端后优先使用该客户端自己的文件或秘密注入方式。Agent 身份私钥仍用 Agent 私有的密钥文件加密，网络代理配置需要限制生成卷的文件访问权限。旧开发用的 `compose.ai.yaml` 可继续用于本地开发。 [AI 服务接入](ai-services.md) · [分布式节点](distributed-nodes.md)

管理员的密码管理器也使用 `NEXUS_AI_ENCRYPTION_KEY_FILE`。应用密码使用该密钥派生的独立密钥加密。恢复密码记录需要归档、备份解密密钥和创建归档时使用的应用密码加密密钥。迁移到 `0009` 前先备份，降级到 `0008` 会删除密码记录表。

轮换 Nexus 加密密钥时先创建备份。停止 API 写入，使用短期 Compose 叠加挂载上一把密钥，并将 `NEXUS_AI_PREVIOUS_KEY_FILE` 指向容器内旧密钥，将当前 key 路径指向新密钥。执行 `dc run --rm --no-deps api python -m nexus_server.rotate_secrets`。该命令在一个事务内重新加密供应商和模型服务凭据、密码管理器中的应用密码、MFA 密钥、告警渠道凭据、远程备份凭据、OpenList 和 MCP 凭据。旧版钉钉渠道中的明文访问令牌会在本次轮换或重新保存渠道时转为密文。成功后移除上一把密钥的挂载，启动 API 并复查模型连接与密码管理器。单独封存与保留备份对应的历史密钥。接入的供应商密钥可从模型网关原地轮换。数据库密码与 LiteLLM 密钥轮换按各自服务的流程执行，LiteLLM 的持久盐与现有数据库一同保留。

## 从 v1.0.0 升级到 v1.1.0

1. 按下文创建并校验加密备份，单独保管备份密钥和现有 Nexus 加密密钥。
2. 从 `v1.1.0` 标签重建 API 和 Web，沿用原 Compose 项目名、叠加文件、数据卷和密钥挂载。API 启动时将 `0008` 数据库迁移到 `0009`。
3. 登录控制台，核对原应用的状态与入口。首次启用密码管理器时可录入应用密码。此前已使用 `0009` 的部署可用原密钥查看和复制已有条目。

如需回到 v1.0.0，请用升级前的备份恢复到新卷。直接降级到 `0008` 会删除密码记录表。

## 备份和恢复

备份使用 SQLite 在线快照和带认证的 AES-256-GCM 加密。使用秘密管理器生成单独的 32 字节随机密钥并以 Base64URL 保存。归档保存在挂载到 `/backups` 的受限目录，验证命令会检查加密认证、SQLite 完整性和 Alembic 修订版。备份失败时不会发布最终文件。存档和密钥分别转存，定期在空的数据卷里演练恢复。

使用 `compose.backup.yaml` 后，Web 管理页和 CLI 均将归档写入容器内的 `/backups`，对应宿主机的 `NEXUS_BACKUP_DIRECTORY`。Web 页面只登记自己创建或拉取的归档。创建归档时，API 优先在数据库所在卷的私有临时目录中生成明文快照，目录不可写时使用系统临时目录。请为该卷预留至少一份数据库副本的空间并限制访问权限。

使用旧版 `0025` 脚本升级过的部署，请将计划备份的记录 ID 和计划 ID 与升级前的加密备份比对。旧脚本重建计划表时可能清空历史关联，导致这些记录不再参与计划保留策略。已升级的数据库不会重新执行该脚本。先将旧备份恢复到独立目录核对，避免覆盖当前数据或按文件名猜测计划归属。

```sh
export NEXUS_BACKUP_DIRECTORY=/secure/nexus/backups
export NEXUS_BACKUP_KEY_PATH=/secure/nexus/backup-key

dc() { docker compose -f compose.yaml -f compose.production.yaml -f compose.backup.yaml "$@"; }
name="nexus-$(date -u +%Y%m%dT%H%M%SZ).backup"
dc run --rm --no-deps api python -m nexus_server.backup create "/backups/$name"
dc run --rm --no-deps api python -m nexus_server.backup verify "/backups/$name"
```

选择独立项目名和空卷演练。恢复命令只创建新文件，若目标已存在会拒绝写入。以支持快照修订版的 Nexus 执行恢复，启动时 Alembic 会将合法旧版数据库升级到当前版本。升级失败时可用升级前的快照恢复到新卷，再启动旧版镜像。

```sh
export NEXUS_HTTPS_PORT=9443
dc -p nexus-restore run --rm --no-deps api python -m nexus_server.backup restore   "/backups/$name" --destination /data/nexus.db
dc -p nexus-restore run --rm --no-deps api python -m nexus_server.accounts reset-local
dc -p nexus-restore up --build --wait api web
```

备份涵盖账户配置、应用和节点记录、网络策略、任务信息、加密的应用密码和供应商凭据。第三方应用数据卷、LiteLLM PostgreSQL、ComfyUI 图片、模型文件、证书和外部密钥分别用各自的工具备份。恢复网络管理时使用新生成的配置卷，并提供与备份配套的代理秘密和第三方服务。恢复 LiteLLM 和 ComfyUI 的同一时间点数据后，再开放对应功能。

恢复时会清除旧会话和登录事务，暂时停用外部账户，撤销应用密钥、节点身份及未使用的邀请。待执行或正在执行的命令不重放，任务保留中断记录。开放入口前更换本地管理员密码，核对账号后逐个启用，为客户端重新签发密钥，为 Agent 创建新的加密身份并重新注册。核对 GPU 执行器绑定和数据库中断记录，再恢复原有任务。独立演练需要核对应用数量与权限，并模拟终止 API 后重新启动。

## 复验

运行 `uv run --locked --directory apps/server python ../../tests/integration/smoke_production.py`。设置 `NEXUS_SMOKE_AGENT` 指向为 Docker Engine 架构编译的 Linux Agent 后，会用 20 个独立 Agent 身份，配合 100 个外部应用条目和 120 个 HTTPS 请求测量管理 API 延迟。用于登录的 Keycloak 部署、密码和证书均是独立测试资源。测试不会启动真实用户项目。

依赖检查使用 `uv audit --preview --locked --directory apps/server`、`npm audit --registry=https://registry.npmjs.org` 和 `govulncheck ./...`（从 `apps/agent` 执行）。这些命令检查语言依赖与 Go 可达代码，第三方镜像与用户安装的扩展需要按各自发布流程升级。
