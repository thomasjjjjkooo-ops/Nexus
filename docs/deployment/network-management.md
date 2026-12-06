# 网络管理

Nexus 的 **网络规则** 页面管理 Caddy 的域名、路径和访问控制，也能为 ComfyUI 和 code-server 分配出站代理组。三种组件使用仓库中的固定 Docker 镜像。代理引擎与 Caddy 管理接口都不发布到宿主机。

## 在 Docker Desktop 启动

在仓库根目录执行。若要同时运行第 3 阶段的模型网关，加入原有的 `compose.ai.yaml` 与密钥环境文件。

```sh
dc() {
  docker compose -f compose.yaml -f compose.docker.yaml \
    -f compose.ai-clients.yaml -f compose.network.yaml -f compose.network-apps.yaml "$@"
}
dc up --build --wait --wait-timeout 180 web nexus-ingress comfyui code-server
```

新数据库需要运行 `dc exec api python -m nexus_server.admin admin`，已有管理员可直接登录。Caddy 默认发布 `127.0.0.1:8083` 和 `127.0.0.1:8443`。Compose 会检查宿主机端口是否被占用。请在启动前通过 `NEXUS_INGRESS_HTTP_PORT` 或 `NEXUS_INGRESS_HTTPS_PORT` 选择其他端口。API 与应用管理端口仍使用各自的 Compose 设置。

## 配置入站

1. 打开 **网络规则**，填写域名、路径和目标服务。默认目标包含 ComfyUI 与 code-server。定制目标时，将 `NEXUS_NETWORK_TARGETS` 设置为 JSON 对象。每个目标包含 `name`、不带路径的 `url` 和可选的 `health_path`。地址从 Nexus 的 Docker 网络解析。
2. 选择 HTTP、本地 CA 或公网 ACME。需要限制访问时填写 CIDR，多个地址可用逗号分隔。留空允许到达 Caddy 监听端口的客户端访问该路由。访问限制根据实际连接的来源地址判断。Caddy 对同域名优先匹配更具体的路径，可按域名开启访问日志，支持原生 WebSocket 升级。对于 ComfyUI 等没有原生账号密码登录界面的应用，可勾选 **启用 Nexus 通用登录保护**（可选限定允许登录的 Nexus 角色），Caddy 会自动在该域名下挂载 `/__nexus_auth/*` 与 `forward_auth` 前置鉴权，支持浏览器跳转登录、TOTP MFA、WebSocket 鉴权及会话集中吊销（外部 Caddy / Nginx / Traefik 可在 **应用登录网关** `/app-auth` 页面一键复制配置片段）。 [Caddy 反向代理](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy)
3. 将规则保存到草稿，点击 **检查配置差异**，确认后点击 **应用配置**。页面会显示生效版本。若应用后的目标服务不通，Nexus 会恢复旧的配置文件和运行状态。
4. 对本地 CA 域名，添加本机 DNS/hosts 解析，并用自己的客户端信任 Caddy 颁发的根证书。可从容器导出公开根证书，执行 `dc exec -T nexus-ingress cat /data/caddy/pki/authorities/local/root.crt > nexus-local-ca.crt`。控制台的 **检查证书** 会显示当前握手取得的证书、颁发者和有效期。

本地可用 `curl -H 'Host: app.nexus.test' http://127.0.0.1:8083/` 验证 HTTP 路由。HTTPS 使用正确的 SNI 和受信任的证书，如 `curl --cacert nexus-local-ca.crt --resolve app.nexus.test:8443:127.0.0.1 https://app.nexus.test:8443/`。

公网 ACME 由 Caddy 执行。要提供公网 HTTPS，部署者需显式设置入站监听地址及对外 80/443 端口，并配置 DNS、防火墙和上游转发。Docker Desktop 的本机验收使用本地 CA。 [Caddy 自动 HTTPS](https://caddyserver.com/docs/automatic-https)

## 配置应用出站

1. 用 `NEXUS_NETWORK_PROXY_ENDPOINTS` 设定授权的代理节点，例如 `[{"host":"proxy.example.net","port":3128}]`。若要测量端到端连通性，将 `NEXUS_NETWORK_PROBE` 设置为从所选代理可访问的 HTTP(S) 检查地址。重新创建 API 容器读取设置。
2. 从授权端点新增 HTTP 或 SOCKS5 节点。可把代理用户名和密码保存在部署方挂载给 API 的只读 JSON 文件，并用 `NEXUS_NETWORK_CREDENTIALS_FILE` 指向容器内文件。结构为 `{"work-proxy":{"username":"…","password":"…"}}`。Nexus 只在控制台显示凭据引用名。引擎配置中的实际凭据只写入对应引擎可读的私有卷，预览会屏蔽凭据值。
3. 创建代理组，勾选成员并选择当前节点。应用可以单独设为直连，也可以选择代理组。当前 ComfyUI 的 HTTP(S) 请求通过 Mihomo，code-server 的 HTTP(S) 请求通过 sing-box。两个应用的 Compose 配置会设置独立的代理环境变量。私有服务和 Nexus 自身通过 `NO_PROXY` 直达。 [Mihomo 代理组](https://wiki.metacubex.one/en/config/proxy-groups/) · [sing-box Selector](https://sing-box.sagernet.org/configuration/outbound/selector/)
4. 应用后，可用 **测试当前生效策略** 查看真实端到端延迟。代理组更新会短暂重启对应的出站容器。应用在遵循 HTTP(S) 代理环境变量时使用这些策略，宿主机路由无需改动。

## 校验和恢复

预览调用三个组件各自的原生配置校验命令。已通过语法检查的配置也可能在加载后无法连接上游。Nexus 按版本保存有效配置，记录应用中的恢复标记，再原子替换文件并检查生效结果。Caddy 使用容器内的本地管理接口平滑重载。失败时恢复旧文件，重启或重载受影响的引擎，并保持有效版本。API 重启后会重试尚未确认的恢复。控制台也提供手动恢复入口。 [Caddy CLI](https://caddyserver.com/docs/command-line)

## 重新运行验收

```sh
npm ci
npx playwright install chromium
uv run --locked --directory apps/server python ../../tests/integration/smoke_network.py
```

验收使用独立的 Docker Desktop 项目和动态回环端口。脚本通过 Chromium 操作入站 GUI，检查 Caddy TLS、CIDR、真实应用出站、候选配置阻止与运行后失败回滚。测试会使用自己创建的 HTTP 服务和需要认证的代理，结束后移除测试容器与卷。
