# SillyTavern 多设备同步

每台设备独立运行 SillyTavern 和 Syncthing。在线时，设备通过常驻中枢双向交换文件。离线时，SillyTavern 继续使用本地数据，设备重新连上中枢后恢复同步。Nexus 管理中枢上的配对、暂停、解除配对和目录状态。

```mermaid
flowchart LR
    Console[Nexus 控制台] -->|仅管理员| API[Nexus API]
    API -->|Unix socket| Hub[Syncthing 中枢]
    A[设备 A 的酒馆数据] <-->|Syncthing TLS，经 Tailscale 或私有 LAN| Hub
    B[设备 B 的酒馆数据] <-->|Syncthing TLS，经 Tailscale 或私有 LAN| Hub
    Hub --> Store[(中枢文件与版本)]
```

## 启用中枢

在树莓派、VPS 或其他常驻 Nexus 主机上部署。下例使用现有 Compose 项目。保留它原有的 `-f` 参数及项目名，再添加同步叠加文件。Syncthing 的管理 API 通过共享 Unix socket 连接 Nexus。主机只发布 Syncthing 文件传输端口，默认绑定回环地址。多设备部署时填入中枢的 Tailscale IPv4 或私有 LAN IPv4，并将端口访问限制到参与同步的设备。

```sh
install -d -m 700 "$HOME/.config/nexus/tavern-sync"
export NEXUS_TAVERN_SYNC_KEY_PATH="$HOME/.config/nexus/tavern-sync/api-key"
(umask 077; set -C; openssl rand -hex 32 > "$NEXUS_TAVERN_SYNC_KEY_PATH")
chmod 644 "$NEXUS_TAVERN_SYNC_KEY_PATH"
export NEXUS_TAVERN_SYNC_BIND=100.64.0.10  # 替换为实际私网 IP
docker compose -f compose.yaml -f compose.tavern-sync.yaml up --build --wait
```

密钥文件位于权限为 `0700` 的目录中，文件需让非 root 的 API 容器进程在挂载后读取。若 `22000` 已占用，设置 `NEXUS_TAVERN_SYNC_PORT`，设备端连接地址使用同一端口。中枢身份、配对及文件保存在 `tavern-sync-data` 卷。首次配对时 Nexus 为中枢关闭全局/局域网发现、公共中继和 NAT 映射，因此设备端应填写固定中枢地址。

### 接入已有 Docker 酒馆的数据卷

也可以让中枢直接为运行在同一 Docker Engine 上的酒馆同步数据。**从第一次配对开始**加上 `compose.tavern-sync-local.yaml`。它只引用已存在的 Docker 卷，使用 UID `1000` 访问，适用于 `compose.ai-clients.yaml` 或 Nexus 应用目录部署的酒馆。默认同步 `default-user`，可设置 `NEXUS_TAVERN_SYNC_USER` 为一个已有用户目录名。先备份数据，确认容器的 `/home/node/app/data` 对应哪个卷，并完成该酒馆用户目录的初始化。

```sh
export NEXUS_TAVERN_SYNC_VOLUME=nexus_tavern-data  # 替换为实际数据卷名
docker compose -f compose.yaml -f compose.ai-clients.yaml \
  -f compose.tavern-sync.yaml -f compose.tavern-sync-local.yaml up --build --wait
```

保留 Nexus 原本使用的叠加文件组合。如果酒馆由应用目录独立部署，只需在 Nexus 主项目添加两个同步叠加文件，并填入该酒馆的实际卷名。每个中枢对应一个用户的数据。如果要切换数据卷或迁移中枢目录，先备份并迁移已有文件和 Syncthing 状态，确认旧目录停用后再接入新目录。

## 配对其他设备

1. 使用 Nexus 管理员账号打开 **SillyTavern 同步**（`/tavern-sync`），查看中枢 ID。
2. 在 Windows、macOS、Linux 或 Android 上启动 Syncthing。Android 上需给客户端与酒馆访问同一目录的权限，并允许后台运行。先备份各设备已有的酒馆数据，初次同步建议先让主设备完成同步，再接入其他设备。已有两份不同历史时，先将各自的版本保存在共享目录之外。
3. 从设备端 Syncthing 复制本机设备 ID，在 Nexus 填入设备名称和 ID，选择共享目录，再点 **配对设备**。
4. 在设备端添加远程设备，输入中枢 ID，地址填 `tcp://<中枢私网主机>:22000`。让 Nexus 中枢和设备端相互信任，配对才会生效。每台设备只需连接这个中枢。
5. 逐个接受中枢提供的文件夹，核对 Nexus 显示的文件夹 ID。文件夹路径必须是酒馆对应用户目录下的子目录，例如 `SillyTavern/data/default-user/chats`，类型为 **发送与接收**。请用设备端 Syncthing 的状态确认该端同步完成，再打开或刷新酒馆。

独立安装使用 SillyTavern 的实际 `dataRoot`。启用多用户后，将 `default-user` 替换为对应账号目录名，所有加入同一中枢的设备会共享同一组文件。Windows 端和 Android 客户端应使用其可实际读写的路径。 [SillyTavern 的数据目录](https://docs.sillytavern.app/administration/) · [Syncthing 配对指南](https://docs.syncthing.net/intro/getting-started.html)

## 同步范围与恢复

- Nexus 只创建选中的独立共享目录，涵盖角色卡、私聊、世界书、群组、群聊、用户头像、模型预设、指令、上下文和系统提示词。`secrets.json`、`settings.json`、程序配置、扩展、缓存和日志留在本机。只向同一信任域内的设备共享；中枢保存可读取的文件，目录中的任何文本也会原样传输。
- 状态表显示中枢的运行状态、待同步项和接收错误。**重新扫描**会让中枢检查该目录的本地变更。**暂停**会切断此设备与中枢之间的同步。**解除配对**移除设备及其共享授权，已传输到各端的文件会保留。
- 两台设备同时修改同一聊天时，Syncthing 以文件为单位处理冲突，保留 `*.sync-conflict-*` 副本。恢复前先暂停相关设备并备份两个版本。在酒馆外比较或合并副本，将确认后的内容写回原文件，再恢复同步并刷新酒馆。 [Syncthing 冲突处理](https://docs.syncthing.net/users/syncing.html#conflicting-changes)
- 中枢对被其他设备删除或覆盖的文件保留 30 天的阶梯式版本，存放在各目录的 `.stversions` 下。删除也会同步。需要完整回滚时，同时备份中枢数据卷和任何直接挂载的酒馆数据卷。Nexus 的 SQLite 备份记录配对审计事件，Syncthing 身份、同步状态与文件由卷单独持久化。 [Syncthing 文件版本](https://docs.syncthing.net/users/versioning.html)

当前使用一个常驻中枢和一个逻辑酒馆用户。中枢离线时各设备继续编辑本地数据。若要跨不互信的用户隔离、管理多组中枢或在 Nexus 内合并聊天内容，需要独立的配置和数据边界。
