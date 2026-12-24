# AI 服务部署与验证

Nexus 在 **模型网关** 中管理 LiteLLM 的供应商、模型别名和应用密钥，在 **工作流** 中提交并查看 ComfyUI 任务。应用使用 OpenAI 兼容的 `/llm/v1/models` 和 `/llm/v1/chat/completions`。同一模型别名可分配给多个使用独立密钥的客户端。

## 启动网关和客户端

在仓库根目录为新环境生成一次本地密钥文件。如果已有部署，请继续使用它的密钥文件。备份加密密钥和 LiteLLM 盐值时一并保管 Nexus 与 LiteLLM 的数据库。

```sh
(
  umask 077
  set -C
  {
    printf 'NEXUS_LITELLM_KEY=sk-%s\n' "$(openssl rand -hex 32)"
    printf 'NEXUS_LITELLM_SALT_KEY=sk-%s\n' "$(openssl rand -hex 32)"
    printf 'NEXUS_LITELLM_DB_PASSWORD=%s\n' "$(openssl rand -hex 32)"
    printf 'NEXUS_AI_ENCRYPTION_KEY=%s\n' "$(openssl rand -base64 32 | tr '+/' '-_')"
    printf 'NEXUS_AI_ALLOWED_BASES=http://comfyui:8188\n'
  } > .env.ai
)

dc() {
  docker compose --env-file .env.ai -f compose.yaml -f compose.ai.yaml -f compose.ai-clients.yaml "$@"
}

dc up --build --wait --wait-timeout 180 api web litellm comfyui sillytavern
dc exec api python -m nexus_server.admin admin
```

第二条 `dc` 命令用于初始化新数据库。已有账号可以继续登录。若需要 Docker 管理，在函数中加入 `-f compose.docker.yaml`。Nexus、第三方 Web 界面均默认发布在本机回环地址，LiteLLM 和 PostgreSQL 通过 Docker 内部网络访问。

1. 打开 Nexus 控制台的 **模型网关**。新增一个供应商，注册上游模型并设置统一别名，然后点击 **测试连接**。OpenAI 格式的本地服务需要填写完整基础地址（通常以 `/v1` 结尾），Ollama 使用不带 `/v1` 的服务器基础地址。自定义地址必须与 `NEXUS_AI_ALLOWED_BASES` 中的条目完全匹配。修改该变量后，执行 `dc up -d api` 以更新容器配置。
2. 为 Open WebUI、SillyTavern 和 code-server 分别生成应用密钥。界面在生成时显示一次完整密钥。可随时撤销某个客户端的密钥。
3. 在 SillyTavern 的 **API Connections** 里依次选择 **Chat Completion** 和 **Custom (OpenAI-compatible)**。填写基础地址 `http://api:8000/llm/v1`、该客户端自己的密钥和 Nexus 模型别名，再点击 **Connect** 和 **Test Message**。 [SillyTavern 连接文档](https://docs.sillytavern.app/usage/api-connections/openai/)
4. 给 `.env.ai` 添加 `NEXUS_OPENWEBUI_GATEWAY_KEY` 和 `NEXUS_CODE_GATEWAY_KEY`，分别填入对应的应用密钥。执行 `dc up --wait --wait-timeout 180 open-webui code-server`。Open WebUI 首次访问时创建管理员。code-server 的首次登录密码位于容器中的 `/home/coder/.config/code-server/config.yaml`，可在自己的终端执行 `dc exec code-server cat /home/coder/.config/code-server/config.yaml` 查看。IDE 终端和支持 OpenAI 兼容接口的扩展可以使用 `OPENAI_BASE_URL` 和 `OPENAI_API_KEY`。扩展的安装与模型别名由使用者选择。 [Open WebUI 环境变量](https://docs.openwebui.com/reference/env-configuration/)
5. 在 Nexus 的 **Token 用量** 查看各客户端与模型的请求数、Token 和耗时。Token 以供应商返回值为准，流式调用支持统计首 Token 时间。

| 原生界面    | 默认入口                           |
| ----------- | ---------------------------------- |
| Nexus       | [本机 5173](http://127.0.0.1:5173) |
| ComfyUI     | [本机 8188](http://127.0.0.1:8188) |
| SillyTavern | [本机 8081](http://127.0.0.1:8081) |
| Open WebUI  | [本机 3000](http://127.0.0.1:3000) |
| code-server | [本机 8082](http://127.0.0.1:8082) |

若这些端口已被占用，通过 `NEXUS_WEB_PORT`、`NEXUS_COMFY_PORT`、`NEXUS_TAVERN_PORT`、`NEXUS_OPENWEBUI_PORT`、`NEXUS_CODE_PORT` 修改对应端口。同网络的客户端仍用 `http://api:8000/llm/v1`。

## 执行 ComfyUI 工作流

在 **工作流** 注册 `http://comfyui:8188`。可以从 ComfyUI 导出 API 格式的 JSON，或在 Nexus 里点击 **使用示例工作流**。保存并选择实例和工作流，点击 **提交工作流**。可以查看运行状态、当前节点、上游事件数，以及节点发出时的数值进度。运行结束后点击结果图片或下载。示例使用 ComfyUI 内置的 `EmptyImage` 和 `SaveImage`，可以在 CPU 上运行，扩散工作流需要在 ComfyUI 实例中另行安装相应模型。Apple Silicon 的 Docker Desktop 可以用 amd64 模式运行此 CPU 镜像。 [ComfyUI 服务器接口](https://docs.comfy.org/development/comfyui-server/comms_routes)

运行记录和结果索引保存在 Nexus，图像文件保存在 ComfyUI。需要长期保留的图像请使用 `SaveImage`，并保留 Compose 的 `comfy-output` 卷。Nexus 支持取消仍在队列里的单个任务，正在执行的任务可在 ComfyUI 原生界面查看。Nexus 重启后按已存的上游任务 ID 查询历史，未收到上游 ID 的中断提交需要手动核对。默认单个 Nexus 进程依次提交工作流。

## 密钥与日志

供应商密钥使用 Fernet 加密后存入 Nexus SQLite，应用密钥只保存摘要。LiteLLM 用自己的盐值加密动态模型中保存的密钥。Nexus 在普通日志和审计中记录必要的动作或状态，用量表只记录计数、模型和时间。第三方应用自己的配置、数据卷和 Docker 容器环境仍需由本机操作者保护。工作流应来自受信任的作者，提交前在原生编辑器审阅自定义节点。 [LiteLLM 动态模型配置](https://docs.litellm.ai/docs/proxy/ui_store_model_db_setting)

## 在 Docker Desktop 重跑验收

安装 Chromium 并下载固定的验收模型。脚本会校验 GGUF，跑真实的 llama.cpp 推理，并使用单独的 Compose 项目和随机回环端口。结束后会移除验收项目的容器与数据卷。

Windows 上的脚本按 LF 换行写入临时推理密钥。如果自行生成 `--api-key-file`，同样使用 LF。固定版本的 Linux 服务会保留 CRLF 中的回车字符，导致原本一致的密钥校验失败。 [llama.cpp b12949 的密钥文件读取逻辑](https://github.com/ggml-org/llama.cpp/blob/b12949/common/arg.cpp#L3462-L3475)

```sh
npm ci
npx playwright install chromium
curl --fail --location \
  'https://huggingface.co/bartowski/SmolLM2-135M-Instruct-GGUF/resolve/09816acd5d99df7be770d85ea30822623dab342c/SmolLM2-135M-Instruct-Q4_0.gguf' \
  -o /tmp/nexus-smollm2-135m-q4_0.gguf
NEXUS_SMOKE_MODEL_FILE=/tmp/nexus-smollm2-135m-q4_0.gguf \
  uv run --locked --directory apps/server python ../../tests/integration/smoke_ai.py
```

验收脚本检查 Open WebUI 的普通和流式响应、SillyTavern 的原生测试消息，以及两者通过同一模型别名调用后各自的 Token 记录。脚本也检查 code-server 终端对模型列表的访问、ComfyUI 的上游 WebSocket 事件和有效 PNG，并从 Nexus 浏览器界面提交工作流、查看进度和预览结果。最后检查普通容器日志是否含有本次生成的密钥和测试提示标记。
