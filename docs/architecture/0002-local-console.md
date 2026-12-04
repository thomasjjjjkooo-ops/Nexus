# ADR 0002 · 单机应用管理

保留单实例 FastAPI 与 SQLite。管理员在部署端通过 CLI 初始化，管理接口使用持久化会话。应用注册保存外部服务信息或一个经过授权的完整 Docker 容器 ID。

控制台独立查询应用配置、单个应用状态和系统资源。资源每五秒刷新，应用状态每十秒更新。单次状态查询失败时，其他应用和系统指标仍可显示。主机原生启动采集本机指标，容器内采集 Nexus 运行环境可见的指标。网络速率来自采样期间的实际字节差，CPU 使用率和磁盘、内存数据来自 psutil。 [psutil](https://psutil.io/)

外部应用适配器提供 HTTP 健康探测。Docker 适配器通过 Unix socket 调用固定的 Engine API v1.48，根据容器状态和日志驱动声明操作能力。API 进程启动时可选择连接本地 socket。容器内的配置入口由 Compose 叠加文件提供。 [Docker Engine API](https://docs.docker.com/reference/api/engine/version/v1.48/) · [HTTP 客户端传输](https://www.python-httpx.org/advanced/transports/)

应用注册的编辑和删除影响 Nexus 的记录。生命周期操作单独授权和记录审计。工作流中的隔离 smoke 测试验证已有容器接入、禁止管理未标记容器、生命周期、日志和重启后的数据读取。
