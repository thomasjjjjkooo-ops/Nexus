# 分布式节点

在 Nexus 控制台的 **节点** 页面生成一次性邀请码。Go Agent 通过独立 HTTPS 网关注册，并主动发送签名心跳。节点无需开放入站端口。页面显示在线状态、最后一次有效指标、节点分组、标签和远程操作记录。

## 启动节点网关

从仓库根目录运行。已有受信任证书时，可直接填写 TLS 证书和私钥路径。下例生成私有 CA 与服务器证书。为跨设备部署添加 Agent 使用的实际 DNS 名或 IP，该值必须列在证书 SAN 中。

```sh
uv run --locked --directory apps/server python -m nexus_server.node_tls \
  ../../.node-tls --host 127.0.0.1

export NEXUS_NODE_TLS_CERT=.node-tls/server.pem
export NEXUS_NODE_TLS_KEY=.node-tls/server-key.pem

docker compose -f compose.yaml -f compose.nodes.yaml \
  up --build --wait --wait-timeout 120
```

新数据库需要用 `docker compose exec api python -m nexus_server.admin admin` 初始化管理员。节点网关默认监听宿主机的 `127.0.0.1:8444`。跨设备部署时设置 `NEXUS_NODE_BIND` 为可达的私有网接口，必要时用 `NEXUS_NODE_PORT` 修改端口。Agent 连接的地址应与证书一致。分发给 Agent 的文件只有公开的 `ca.pem`，服务器和 CA 私钥仍由部署者保管。

网关的 TLS 证书可在 Docker 的命名卷之外保存。生成工具把密钥放在权限为 `0700` 的目录内，Compose 只向独立网关容器挂载证书及 TLS 私钥。轮换证书时，先让现有 Agent 信任新 CA，再重建网关服务。

## 构建和注册 Agent

Agent 使用 `apps/agent/go.mod` 指定的 Go 工具链。支持 Linux amd64/arm64、macOS arm64、Windows amd64。用 `GOOS` 和 `GOARCH` 交叉构建时，将 `CGO_ENABLED` 设为 `0`。Windows 输出文件使用 `.exe` 扩展名。 [Go 官方下载](https://go.dev/dl/)

```sh
(cd apps/agent && go build -trimpath -o ../../nexus-agent .)
```

在节点上准备专用目录，并建立一个独立加密密钥。以下为 macOS 或 Linux 示例。Windows 可使用运行 Agent 的账号专用目录，并将随机 32 字节编码为 Base64 写入 `state.key`。使用私有 CA 的节点需要把 CA PEM 安全地复制到本地。

```sh
(
  umask 077
  mkdir -p .nexus-agent
  set -C
  openssl rand -base64 32 > .nexus-agent/state.key
)
```

在 **节点** 创建邀请码，把完整值写入节点私有目录中的 `invitation` 文件。邀请码十分钟过期且只能使用一次。无 Docker 授权时，Agent 只上报身份、系统资源和心跳。启动示例中的网关地址适用于控制平面同一台设备。远程节点使用实际网关地址。

```sh
./nexus-agent \
  --server https://127.0.0.1:8444 \
  --ca .nexus-agent/ca.pem \
  --state-dir .nexus-agent/data \
  --state-key-file .nexus-agent/state.key \
  --enroll-token-file .nexus-agent/invitation
```

首次上线后，可以删除邀请码文件。常驻运行时使用该平台的进程管理器，保留同一份加密身份与状态密钥。撤销节点后，控制台保留最后一次心跳与审计记录，当前模型清单和汇总统计会排除该节点。节点磁盘上的模型文件不受影响。要重新注册，创建新的邀请码并使用新的状态目录。

指标来自运行 Agent 的环境。容器内运行时使用 `--scope container`，磁盘指标默认对应状态目录所在文件系统，可用 `--disk-path` 指定监控位置。

## 授权远程 Docker 操作

在创建邀请码时勾选容器清单，并按需分别授权日志与生命周期。Docker 操作需要另外在 Agent 上指定本地端点。Linux 可用 `--docker-endpoint unix:///var/run/docker.sock`，macOS Docker Desktop 可使用其当前 Unix socket。Windows 使用 `--docker-endpoint npipe:////./pipe/docker_engine`。节点运维者可以加 `--docker-read-only` 来限制为清单与日志。 [Docker Engine API](https://docs.docker.com/reference/api/engine/version/v1.48/)

在希望纳入该节点管理的容器上设置 `io.nexus.node-managed=true`。控制平面检查节点授权、心跳与容器清单，Agent 在执行前再次核对容器的完整 ID 和标签。页面支持启、停、重启，以及有限长度的 stdout 和 stderr 日志。每台节点同时处理一项远程操作。

节点连续 25 秒无心跳时显示离线，保留最后一份报告并拒绝新操作。命令只下发一次。连接中断时，未送达的命令会过期，已下发但未收到回执的命令会显示 **结果未确认**。Agent 会在下次成功连接时提交保存的回执，操作方可以结合容器的实况判断结果。

若注册成功但心跳一直被拒绝，核对节点与网关的系统时钟。签名时间允许 60 秒偏差。

## 复验

可先运行 `(cd apps/agent && go vet ./... && go test ./...)`。真实 Docker Desktop 验收需要已编译的本机 Agent 与适配 Docker Engine 架构的 Linux Agent。Apple Silicon 示例：

```sh
(cd apps/agent && CGO_ENABLED=0 go build -o /tmp/nexus-agent-host .)
(cd apps/agent && CGO_ENABLED=0 GOOS=linux GOARCH=arm64 go build -o /tmp/nexus-agent-linux .)
npm ci
npx playwright install chromium
NEXUS_SMOKE_NATIVE_AGENT=/tmp/nexus-agent-host \
NEXUS_SMOKE_LINUX_AGENT=/tmp/nexus-agent-linux \
  uv run --locked --directory apps/server python ../../tests/integration/smoke_nodes.py
```

脚本使用独立 Compose 项目与临时身份。它检验 TLS 信任、两个不同的节点身份、系统指标、浏览器远程日志、Docker 授权、离线判定与原身份重连，并在结束后清理验收资源。
