# 内置应用模板

每个模板是 `catalog/templates/` 中一份仓库维护的 YAML 文件。服务端启动时会校验模板。目录只接受仓库维护的固定镜像和参数。

| 字段                                         | 用途                                              |
| -------------------------------------------- | ------------------------------------------------- |
| `id`、`name`、`category`                     | 模板标识、显示名称和目录分类                      |
| `source`、`image_source`、`documented_setup` | 上游文档、镜像发布方和首次配置参考                |
| `versions`                                   | 可选版本、带 OCI 摘要的镜像、各平台镜像层下载大小 |
| `runtime`                                    | Docker 入口、参数和只读配置内容                   |
| `ports`                                      | 端口标识、容器端口及建议的本地宿主机端口          |
| `volumes`                                    | Nexus 所有的命名卷及容器内挂载点                  |
| `environment`                                | 用户可选的非敏感环境变量值及默认值                |
| `healthcheck`                                | HTTP、命令检查或 Docker 进程状态                  |
| `requirements`                               | 最低 CPU、内存与 GPU 运行时要求                   |

镜像大小来自固定镜像清单的压缩层大小。实际传输量取决于本地缓存，落盘大小和模型大小需单独考虑。端口检查会检查 Docker 已发布的端口，原生模式还会检查本地回环端口的占用。Compose 启动时会再次按实际绑定结果报告冲突。

首批包含 OpenList（AList 系列）、ComfyUI、SillyTavern、code-server、Open WebUI、LiteLLM、Ollama、Caddy、Mihomo 和 sing-box，现已扩展纳入 vLLM、n8n、Qdrant、Speaches、Kokoro TTS 与 SearXNG，并支持管理员在控制台导入经同等安全策略校验的自定义 YAML 模板及通过 `secret:<password_id>` 绑定密码管理器凭据。Mihomo 和 sing-box 提供本地 TCP 代理示例，默认使用直连配置。路由配置管理在后续阶段提供。

更新模板时先核对上游版本、镜像清单和健康检查路径，并执行目录测试。修改将影响容器布局的卷标识时，需要同时设计明确的数据迁移。

模板可给 `volumes` 中的条目声明数字 `owner`。Nexus 会为新卷设置该 UID 和 GID，并关闭镜像对该卷的初始化复制。OpenList 以镜像自带的 UID 1001 和 GID 1001 写入数据卷。 [OpenList Docker 安装说明](https://doc.oplist.org/guide/installation/docker)
