# Change Log

## Unreleased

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
