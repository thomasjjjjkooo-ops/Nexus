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

## 应用访问与出站预设

在 **网络规则 → 应用访问预设** 选择已有的入站目标。预设会创建独立域名的 HTTPS 规则，默认通过 Nexus 限制为管理员登录。将规则加入草稿后，使用 **检查配置差异 → 应用配置**。同一域名已有其他规则时，请选新域名，或直接在 **入站规则** 中编辑现有规则。

| 访问方式               | 配置要点                                                                                                                                                                           |
| ---------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **本机 HTTPS**         | 自动填入 `<目标标识>.nexus.localhost`。保留 Caddy 的默认回环监听，在本机信任 Caddy 公开根证书。默认端口下，ComfyUI 地址为 `https://comfyui.nexus.localhost:8443`。                 |
| **指定网段 HTTPS**     | 填内部域名和允许访问的 CIDR。把域名解析到私网监听地址，配置 `NEXUS_INGRESS_BIND` 让这些客户端能到达入口，并在客户端信任 Caddy 公开根证书。CIDR 使用 Caddy 实际收到的连接来源地址。 |
| **公网 HTTPS（ACME）** | 填公网域名，提前配置 DNS、Caddy 公网监听和 80/443 端口转发。Caddy 使用 ACME 管理证书。                                                                                             |
| **Cloudflare Tunnel**  | 使用本地 CA 保护源站，并生成可复制的 cloudflared 入站 YAML。填 Cloudflare 管理的域名和 Nexus 的宿主机 HTTPS 端口。                                                                 |

Cloudflare Tunnel 预设对应本地管理的隧道。先应用 Nexus 规则，让宿主机上的 cloudflared 可以访问 Caddy 回环端口。将 Caddy 的公开根证书保存到 YAML 的 `caPool` 路径，或把该路径改为 cloudflared 服务账号可读的位置。用 `originServerName` 和 `httpHostHeader` 保留源站证书校验和域名路由。将生成的域名条目合并到已有隧道的 `ingress`，并保留末尾兜底规则。保留该隧道自己的 `tunnel` 和 `credentials-file` 设置，运行 `cloudflared tunnel ingress validate`，再在 Cloudflare 中将该域名关联到隧道。 [Cloudflare 配置文件](https://developers.cloudflare.com/tunnel/features/locally-managed-tunnels/configuration-file/) · [HTTPS 源站验证](https://developers.cloudflare.com/tunnel/troubleshooting/https-origins/)

在 **应用出站预设** 选 ComfyUI 或 code-server，再选直连、HTTP 代理或 SOCKS5 代理。代理方式使用部署中已授权的端点和可选凭据引用。一份草稿会写入所选应用的出站分配，自动创建或复用所需的代理节点和代理组。回切直连会保留可复用的节点和组。启用出站探测后，可以在 **应用出站** 测当前策略。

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

## 跨网接入快捷配置

### Tailscale Peer Relay

在 **网络规则 → Tailscale Peer Relay** 填香港 VPS 的 tailnet 主机名或标签、家庭节点和远程测试设备的主机名或标签，以及 VPS 的 UDP 端口。相关设备使用同一 tailnet 和 Tailscale 1.86 或更新版本。将生成的单条规则加入现有策略的 `grants`，保留设备间访问 ComfyUI 的授权。在 VPS 防火墙及云安全组允许所选 UDP 端口，然后运行面板生成的 VPS 命令。

从远程设备执行 `tailscale ping <家庭节点>` 和 `tailscale status`。持续直连时可以沿用直连。有条件使用 Peer Relay 时，确认状态中的 `peer-relay` 与选定 VPS 一致。使用同一张 ComfyUI 原图比较调整前后的下载时间。撤销试点时删除新增 grant，若此前没有其他中继用途，在 VPS 执行 `sudo tailscale set --relay-server-port=` 并撤销试点防火墙规则。 [Tailscale Peer Relay](https://tailscale.com/docs/features/peer-relay)

### FRP + Caddy 的 ComfyUI 试点

访问链路为浏览器 HTTPS → VPS Caddy → VPS 回环上的 frps 映射 → 家庭端 frpc → 家庭端 Nexus HTTPS / Caddy → ComfyUI。让 frpc 与 Nexus HTTPS 宿主机端口共用回环接口，让 frps 与 VPS Caddy 共用 VPS 回环接口。FRP 客户端和服务端使用相同版本（0.64 或更新版本）。VPS Caddy 使用支持 `tls_trust_pool file` 的构建，例如 Nexus 使用的 2.11。 [FRP 文件令牌](https://gofrp.org/en/docs/features/common/authentication/#loading-token-from-file) · [Caddy HTTPS 上游](https://caddyserver.com/docs/caddyfile/directives/reverse_proxy#https)

1. 在 **网络规则 → FRP + Caddy · ComfyUI** 填 VPS 公网 IPv4 或 DNS 名、独立的 ComfyUI 测试域名，以及三个端口。点击 **将受保护的 ComfyUI 规则加入草稿**，检查差异并应用。该规则默认使用 Caddy 本地 CA 并仅允许管理员登录。FRP 客户端连接家庭端 Nexus HTTPS 端口，默认 `8443`。
2. 将面板生成的 `frps.toml` 和 `frpc.toml` 分别保存至 VPS 和家庭端。为此试点生成独立令牌，如在私有目录运行 `umask 077; openssl rand -hex 32 > token`，确认生成成功后通过 SSH 复制，保持仅服务账号可读。VPS 放入 `/etc/frp/nexus-comfyui/token`。家庭端从保存 `token` 和 `frpc.toml` 的目录启动 frpc。
3. 为 FRP 服务端签发带 `DNS:nexus-frp.internal` SAN 的 TLS 证书。将服务端证书和私钥分别放在 `/etc/frp/nexus-comfyui/relay.crt` 和 `/etc/frp/nexus-comfyui/relay.key`，只将签发 CA 的公开证书作为 `relay-ca.crt` 发给家庭端 frpc。先执行 `frps verify -c frps.toml`、`frpc verify -c frpc.toml`，再启动两端服务。VPS 公网只需为这个 FRP 实例放行面板所选的 TCP 连接端口，试点映射端口由 frps 绑定回环地址。 [FRP 自定义 TLS](https://gofrp.org/en/docs/features/common/network/network-tls/)
4. 从家庭端 Nexus ingress 导出**公开**根证书，例如 `dc exec -T nexus-ingress cat /data/caddy/pki/authorities/local/root.crt > nexus-comfyui-ca.crt`。将它复制到 VPS 的 `/etc/caddy/nexus-comfyui-ca.crt`，与 FRP 的 `relay-ca.crt` 分开。将生成的站点块合入现有 VPS Caddy 配置，为测试域名设置指向该 VPS 的 DNS 记录。执行 `caddy validate --config /etc/caddy/Caddyfile` 后，通过现有服务管理方式重载 Caddy。
5. 用远程浏览器访问测试域名，验证未登录时进入 Nexus 登录页、登录后 ComfyUI 的 `/system_stats` 返回成功、`/ws` 保持 `101 Switching Protocols`，再生成并下载一张测试图。用同一张图与现有 Tailscale 路径测下载耗时。撤销时移除试点域名的 VPS Caddy 站点及 DNS 记录，停止试点 frpc/frps，然后从 Nexus 删除对应入站规则。

## 校验和恢复

预览调用三个组件各自的原生配置校验命令。已通过语法检查的配置也可能在加载后无法连接上游。Nexus 按版本保存有效配置，记录应用中的恢复标记，再原子替换文件并检查生效结果。Caddy 使用容器内的本地管理接口平滑重载。失败时恢复旧文件，重启或重载受影响的引擎，并保持有效版本。API 重启后会重试尚未确认的恢复。控制台也提供手动恢复入口。 [Caddy CLI](https://caddyserver.com/docs/command-line)

## 重新运行验收

```sh
npm ci
npx playwright install chromium
uv run --locked --directory apps/server python ../../tests/integration/smoke_network.py
```

验收使用独立的 Docker Desktop 项目和动态回环端口。脚本通过 Chromium 操作入站 GUI，检查 Caddy TLS、CIDR、真实应用出站、候选配置阻止与运行后失败回滚。测试会使用自己创建的 HTTP 服务和需要认证的代理，结束后移除测试容器与卷。
