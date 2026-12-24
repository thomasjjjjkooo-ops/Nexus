# GPU 资源管理与任务调度

控制台的 **GPU 与任务** 页面显示节点上报的硬件、当前资源、执行器、任务历史和模型驻留状态。需要 CUDA 或 Metal 的任务按资源条件排队。CPU 是独立的计算模式，需要在提交时明确选择。

## 注册资源

用第 5 阶段的部署步骤注册 Agent。升级现有 Agent 后即可使用同一节点身份上报 GPU。GPU 列表的展开项提供配置执行器所需的节点 ID 与设备 ID。 [节点部署指南](distributed-nodes.md)

- NVIDIA Linux 和 Windows 节点读取 NVIDIA 官方 `nvidia-smi` 的 NVML 指标。包括独立显存总量、用量、空闲量、GPU 利用率、温度、功耗和计算进程。驱动无法提供的指标显示为未知。MIG 父设备的空闲量不能用于调度。
- macOS 原生 Agent 通过系统报告识别 Apple GPU。页面显示可用统一系统内存。Metal 调度使用系统的可用内存作保守的准入判断，并把实测独立显存留空。
- 节点离线或 GPU 样本过期后，页面保留最近一次数据，调度器暂停向该设备分配新任务。GPU 资源与任务记录均保存在数据库中。 [NVIDIA System Management Interface](https://docs.nvidia.com/deploy/nvidia-smi/)

## 配置执行器

用 `NEXUS_GPU_EXECUTORS` 配置受信内部地址、计算模式、硬件绑定和允许的模型。地址、模型和 GPU 绑定由部署者配置，任务提交者只选择这些选项。

```json
[
  {
    "id": "cpu-model",
    "kind": "llama",
    "compute": "cpu",
    "base_url": "http://llama-router:8080",
    "cpu_memory_mib": 2048,
    "models": [{ "name": "smollm", "purpose": "chat", "idle_seconds": 300 }]
  },
  {
    "id": "cpu-image",
    "kind": "comfy",
    "compute": "cpu",
    "base_url": "http://comfyui:8188",
    "cpu_memory_mib": 2048
  }
]
```

GPU 执行器使用 `compute: cuda` 或 `metal`，并把 `cpu_memory_mib` 换成 Agent 报告的 `node_id` 和 `device_id`。在配置对应的后端进程时，把它绑定到那块 GPU，例如在 CUDA 后端限制可见设备；Metal 后端选择对应的 Metal 设备。Nexus 按该绑定做资源准入。用于调度的 llama.cpp Router 或 ComfyUI 实例应专用，其他用户流量应使用单独的实例。

llama.cpp Router 使用 `--models-dir` 或 `--models-preset`、`--models-max 0`、`--no-models-autoload` 和 `--slots`。把模型文件和模型启动参数配置在后端。需要认证时，在执行器中设定 `api_key_file` 指向 API 进程可读的只读密钥文件。嵌入模型将 `purpose` 设为 `embedding`，并按模型所需的参数启动。 [llama.cpp Router 接口](https://github.com/ggml-org/llama.cpp/blob/b12949/tools/server/README.md#router-mode)

ComfyUI 地址同时加入 `NEXUS_AI_ALLOWED_BASES`，并在 **工作流** 页注册实例和保存 API 格式工作流。调度队列使用这些工作流执行图像与 LoRA 任务。LoRA 任务需要在目标 ComfyUI 中准备相应的训练节点、模型与工作流。图片结果仍由 ComfyUI 保存。 [ComfyUI 服务接口](https://docs.comfy.org/development/comfyui-server/comms_routes)

## 启动本地 CPU 方案

下例沿用上面的执行器配置。将模型文件放入目录，文件名用 `smollm.gguf`，然后设置真实的模型目录。若同时启用模型网关或节点网关，可组合各自的 Compose 文件。

```sh
export NEXUS_GPU_MODEL_DIR=/path/to/gguf-models
export NEXUS_AI_ALLOWED_BASES=http://comfyui:8188
# 将上面 JSON 保存到本机文件后读取
export NEXUS_GPU_EXECUTORS="$(cat /path/to/executors.json)"

docker compose -f compose.yaml -f compose.ai-clients.yaml -f compose.compute.yaml \
  --profile local-llama up --build --wait --wait-timeout 150 api web comfyui llama-router
```

`local-llama` 启动内部 CPU Router。使用现有 GPU 后端时，把相应地址写入执行器配置即可。API 与任务调度器使用同一个数据库及一个 API 工作进程。

## 排队、模型释放与恢复

- 同一设备与同一执行器各自只持有一个活动分配。调度器先按高、普通、低优先级，再按提交顺序选择可运行任务。资源不足的任务保留在队列，其他可用资源可继续执行。取消等待中的任务会立即生效。
- 估算栏填本次任务需要的额外可用内存，单位是 MiB。实际后端若报告分配失败，历史记录会保留失败原因。调度器会在之后的采样中重新评估仍在排队的任务。
- 自动卸载只处理明确由 Nexus 加载、达到闲置时长的模型。卸载前使用 Router 的槽位接口确认闲置。模型卸载、连接中断和节点失败都不会向宿主机进程发送终止命令。
- llama.cpp 运行中取消会结束本次 HTTP 请求，资源保留到 Router 确认空闲。ComfyUI 使用已知任务 ID 取消，依赖提供逐任务取消接口的版本。控制平面重启后会继续查看已保存的 ComfyUI 运行，结果不确定的推理任务保留原记录和资源分配，直到后端可确认空闲。

## 复验

Docker Desktop 验收使用真实 llama.cpp、ComfyUI 和宿主机原生 Agent。脚本默认检查 macOS 的 Metal 上报。使用 NVIDIA 节点时，设置 `NEXUS_SMOKE_GPU_BACKEND=cuda`，确认宿主机的 `nvidia-smi` 可以读取显存总量、用量和空闲量。两种模式均验证签名心跳、CPU 推理和图像任务。CUDA 模式只验证 GPU 指标上报，推理仍在 CPU 上运行。按[模型下载与校验说明](ai-services.md)准备 SmolLM2 GGUF。

```sh
(cd apps/agent && go build -o /tmp/nexus-gpu-agent .)
npm ci
npx playwright install chromium
NEXUS_SMOKE_GPU_AGENT=/tmp/nexus-gpu-agent \
NEXUS_SMOKE_MODEL_FILE=/tmp/nexus-smollm2-135m-q4_0.gguf \
  uv run --locked --directory apps/server python ../../tests/integration/smoke_compute.py
```

在 Windows 上，脚本通过标准输入将模型写入项目专用的临时卷，再次校验 SHA-256，并将该卷以只读方式挂载到 Router。正常部署仍使用 `NEXUS_GPU_MODEL_DIR` 指定的目录。

有支持 Metal 的原生 `llama-server` 时，设置 `NEXUS_SMOKE_METAL_ROUTER` 为可执行文件路径，可增加 Apple M3 的真实模型运行、显存策略等待和节点掉线恢复验收。脚本用私有 HTTPS 节点网关与临时 Docker 资源，结束时清理验收项目。
