import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import type { FormEvent } from "react";
import type { components } from "@nexus/contracts";
import { api } from "./api";
import { Badge, ErrorBanner, Timestamp } from "./common";
import { language, t } from "./copy";
import { MetricHistoryPanel } from "./metric_charts";

type Api = components["schemas"];
type Resources = Api["ComputeView"];
type Job = Api["JobView"];
type Input = Api["JobInput"];
type Workflow = Api["WorkflowSummary"];
type Model = Api["ComputeModelView"];
const root = "/gpu";
const words = {
  devices: ["GPU inventory", "GPU 资源"],
  noGpu: [
    "Waiting for GPU reports from an enrolled node.",
    "等待已注册节点上报 GPU。",
  ],
  noExecutors: [
    "Configure a compute executor to submit tasks.",
    "配置执行器后即可提交任务。",
  ],
  online: ["Online", "在线"],
  stale: ["Last reported", "最后一次上报"],
  vram: ["Dedicated VRAM", "独立显存"],
  shared: ["Available unified system memory", "可用统一系统内存"],
  usage: ["GPU utilization", "GPU 使用率"],
  power: ["Power", "功耗"],
  temperature: ["Temperature", "温度"],
  processes: ["Compute processes", "计算进程"],
  submit: ["Submit compute task", "提交计算任务"],
  tasks: ["Task history", "任务历史"],
  task: ["Workload", "任务类型"],
  mode: ["Compute mode", "计算类型"],
  executor: ["Executor", "执行器"],
  auto: ["Automatic placement", "自动分配"],
  estimate: ["Estimated memory (MiB)", "预估内存（MiB）"],
  priority: ["Priority", "优先级"],
  prompt: ["Input", "输入"],
  workflow: ["Saved workflow", "已保存工作流"],
  model: ["Model", "模型"],
  allowQueue: ["Wait for resources", "允许等待资源"],
  maxTokens: ["Output token limit", "输出 Token 上限"],
  llm_inference: ["LLM inference", "模型推理"],
  embeddings: ["Embeddings", "向量嵌入"],
  batch_processing: ["Batch inference", "批量推理"],
  image_generation: ["Image workflow", "图像工作流"],
  lora_training: ["LoRA workflow", "LoRA 工作流"],
  model_load: ["Load model", "加载模型"],
  model_unload: ["Unload model", "卸载模型"],
  high: ["High", "高"],
  normal: ["Normal", "普通"],
  low: ["Low", "低"],
  queued: ["Queued", "排队"],
  reserved: ["Reserved", "已分配"],
  running: ["Running", "运行中"],
  canceling: ["Canceling", "正在取消"],
  succeeded: ["Succeeded", "已完成"],
  failed: ["Failed", "失败"],
  canceled: ["Canceled", "已取消"],
  interrupted: ["Interrupted", "已中断"],
  insufficient_memory: ["Insufficient measured memory", "可用资源不足"],
  gpu_unavailable: [
    "GPU telemetry is unavailable or stale",
    "GPU 指标缺失或已过期",
  ],
  node_offline: ["Node is offline", "节点离线"],
  node_maintenance: [
    "Node is in maintenance mode (scheduling paused)",
    "节点处于维护模式（已暂停调度）",
  ],
  maintenance: ["Maintenance", "维护中"],
  resource_busy: ["Resource is busy", "资源正在使用"],
  restored_backup: ["Interrupted by backup restoration", "已因备份恢复中断"],
  backend_unconfigured: ["Backend is unavailable", "后端未就绪"],
  user_canceled: ["Requested by user", "用户已请求取消"],
  cancel_sent: ["The backend accepted the cancellation", "后端已接受取消请求"],
  cancel_unavailable: [
    "Per-task cancellation is unavailable on this backend",
    "此后端暂不支持逐任务取消",
  ],
  no_matching_executor: ["No compatible executor", "没有兼容的执行器"],
  scheduler_restarted: [
    "Controller restarted before confirmation",
    "控制平面重启，结果待确认",
  ],
  held: [
    "Reservation held while backend activity is unconfirmed",
    "后端活动尚未确认，暂保留资源",
  ],
  result: ["Result", "任务结果"],
  images: ["Open workflow progress and images", "查看工作流进度与图片"],
  catalog: ["Model residency", "模型驻留"],
  owned: ["Managed by Nexus", "由 Nexus 管理"],
  loaded: ["Loaded", "已加载"],
  unloaded: ["Unloaded", "已卸载"],
  loading: ["Loading", "正在加载"],
  sleeping: ["Sleeping", "休眠中"],
  unavailable: ["Unavailable", "暂不可用"],
} as const;
const n = (key: string) =>
  Object.hasOwn(words, key)
    ? words[key as keyof typeof words][language === "zh-CN" ? 1 : 0]
    : key;
const types = [
  "llm_inference",
  "embeddings",
  "batch_processing",
  "image_generation",
  "lora_training",
  "model_load",
  "model_unload",
] as const;
const active = (state: string) =>
  ["queued", "reserved", "running", "canceling"].includes(state);
const graphTask = (task: string) =>
  task === "image_generation" || task === "lora_training";
const modelTask = (task: string) =>
  task === "model_load" || task === "model_unload";
const units = (value: number | null | undefined, unit: string) =>
  value == null
    ? "—"
    : new Intl.NumberFormat(language, { maximumFractionDigits: 1 }).format(
        value,
      ) +
      " " +
      unit;

const backendLabel = (backend: string) => {
  if (backend === "cuda") return "NVIDIA CUDA";
  if (backend === "metal") return "Apple Metal";
  if (backend === "rocm") return "AMD ROCm";
  if (backend === "intel") return "Intel Arc";
  return backend.toUpperCase();
};

function Devices({ devices }: { devices: Resources["devices"] }) {
  return (
    <section className="panel editor">
      <h2>{n("devices")}</h2>
      {!devices.length && <p className="muted">{n("noGpu")}</p>}
      <ul className="ai-list">
        {devices.map((item) => {
          const gpu = item.metrics;
          return (
            <li className="compute-device" key={item.node_id + gpu.id}>
              <div>
                <strong>
                  {gpu.name} · {backendLabel(gpu.backend)}
                </strong>
                <small>
                  {item.node_name} ·{" "}
                  <Timestamp
                    value={new Date(gpu.sampled_at * 1000).toISOString()}
                  />
                  {item.maintenance && item.maintenance_reason
                    ? ` · ${item.maintenance_reason}`
                    : ""}
                </small>
                <dl className="node-facts">
                  {gpu.memory_kind === "unified" ? (
                    <div>
                      <dt>{n("shared")}</dt>
                      <dd>{units(item.available_system_mib, "MiB")}</dd>
                    </div>
                  ) : (
                    <div>
                      <dt>{n("vram")}</dt>
                      <dd>
                        {units(gpu.free_mib, "MiB")} /{" "}
                        {units(gpu.total_mib, "MiB")}
                      </dd>
                    </div>
                  )}
                  <div>
                    <dt>{n("usage")}</dt>
                    <dd>{units(gpu.utilization, "%")}</dd>
                  </div>
                  <div>
                    <dt>{n("temperature")}</dt>
                    <dd>{units(gpu.temperature_c, "°C")}</dd>
                  </div>
                  <div>
                    <dt>{n("power")}</dt>
                    <dd>{units(gpu.power_watts, "W")}</dd>
                  </div>
                </dl>
                <details>
                  <summary>{n("processes")}</summary>
                  <div className="muted">
                    {gpu.processes?.length
                      ? gpu.processes.map((process) => (
                          <div key={process.pid}>
                            {process.pid} · {process.name} ·{" "}
                            {units(process.memory_mib, "MiB")}
                          </div>
                        ))
                      : "—"}
                  </div>
                  <small>
                    {gpu.id} · <code>{item.node_id}</code>
                  </small>
                </details>
              </div>
              <div className="status-pair">
                <Badge tone={item.online ? "good" : "muted"}>
                  {n(item.online ? "online" : "stale")}
                </Badge>
                {item.maintenance && (
                  <Badge tone="warn">{n("maintenance")}</Badge>
                )}
              </div>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

function Submit({
  executors,
  administrator,
  onQueued,
}: {
  executors: Resources["executors"];
  administrator: boolean;
  onQueued: (id: string) => void;
}) {
  const [task, setTask] = useState<Input["task_type"]>("llm_inference");
  const [mode, setMode] = useState<Input["compute"]>(
    executors[0]?.compute ?? "cuda",
  );
  const [executor, setExecutor] = useState("");
  const workflow = graphTask(task);
  const management = modelTask(task);
  const eligible = executors.filter(
    (item) =>
      item.compute === mode &&
      (workflow
        ? item.kind === "comfy"
        : item.kind === "llama" || item.kind === "lmstudio"),
  );
  const selected = eligible.find((item) => item.id === executor);
  const models = [
    ...new Set(
      (selected ? [selected] : eligible).flatMap((item) =>
        item.models
          .filter(
            (model) =>
              management ||
              (model.purpose === "embedding") === (task === "embeddings"),
          )
          .map((model) => model.name),
      ),
    ),
  ];
  const workflows = useQuery({
    queryKey: ["compute", "workflows"],
    queryFn: ({ signal }) =>
      api<Workflow[]>("/ai/comfy/workflow-options", { signal }),
    enabled: workflow,
  });
  const action = useMutation({
    mutationFn: (body: Input) =>
      api<Job>(root + "/jobs", { method: "POST", body }),
    onSuccess: (job) => onQueued(job.id),
  });
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const content = String(data.get("input") ?? "").trim();
    action.mutate({
      task_type: task,
      compute: mode,
      executor: selected?.id ?? null,
      priority: (data.get("priority") ?? "normal") as Input["priority"],
      estimated_memory_mib:
        task === "model_unload" ? 0 : Number(data.get("memory")),
      allow_queue: data.has("queue"),
      max_tokens: Number(data.get("max_tokens") ?? 128),
      workflow_id: workflow ? String(data.get("workflow")) : null,
      model: workflow ? null : String(data.get("model")),
      inputs:
        workflow || management
          ? []
          : task === "llm_inference"
            ? [content]
            : content.split(/\r?\n/).filter(Boolean),
    });
  }
  return (
    <section className="panel editor">
      <h2>{n("submit")}</h2>
      <form className="ai-form" onSubmit={submit}>
        <div className="fields">
          <label>
            {n("task")}
            <select
              value={task}
              aria-label={n("task")}
              onChange={(event) => {
                setTask(event.target.value as Input["task_type"]);
                setExecutor("");
              }}
            >
              {types
                .filter((kind) => administrator || !modelTask(kind))
                .map((kind) => (
                  <option value={kind} key={kind}>
                    {n(kind)}
                  </option>
                ))}
            </select>
          </label>
          <label>
            {n("mode")}
            <select
              value={mode}
              aria-label={n("mode")}
              onChange={(event) => {
                setMode(event.target.value as Input["compute"]);
                setExecutor("");
              }}
            >
              <option value="cuda">CUDA</option>
              <option value="metal">Metal</option>
              <option value="cpu">CPU</option>
            </select>
          </label>
          <label>
            {n("executor")}
            <select
              value={executor}
              aria-label={n("executor")}
              onChange={(event) => setExecutor(event.target.value)}
              required={management}
            >
              <option value="">{n("auto")}</option>
              {eligible.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.id}
                  {item.maintenance ? ` (${n("maintenance")})` : ""}
                </option>
              ))}
            </select>
          </label>
          {workflow ? (
            <label>
              {n("workflow")}
              <select name="workflow" aria-label={n("workflow")} required>
                {workflows.data?.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name}
                  </option>
                ))}
              </select>
            </label>
          ) : (
            <label>
              {n("model")}
              <select name="model" aria-label={n("model")} required>
                {models.map((model) => (
                  <option key={model}>{model}</option>
                ))}
              </select>
            </label>
          )}
          {task !== "model_unload" && (
            <label>
              {n("estimate")}
              <input
                name="memory"
                aria-label={n("estimate")}
                type="number"
                min={1}
                max={1048576}
                defaultValue={512}
                required
              />
            </label>
          )}
          <label>
            {n("priority")}
            <select name="priority" defaultValue="normal">
              {["high", "normal", "low"]
                .filter((value) => administrator || value !== "high")
                .map((value) => (
                  <option key={value} value={value}>
                    {n(value)}
                  </option>
                ))}
            </select>
          </label>
          {!workflow && !management && task !== "embeddings" && (
            <label>
              {n("maxTokens")}
              <input
                name="max_tokens"
                aria-label={n("maxTokens")}
                type="number"
                min={1}
                max={1024}
                defaultValue={128}
                required
              />
            </label>
          )}
        </div>
        {!workflow && !management && (
          <label className="ai-json">
            {n("prompt")}
            <textarea
              name="input"
              aria-label={n("prompt")}
              rows={4}
              required
              maxLength={task === "llm_inference" ? 8000 : 64000}
            />
          </label>
        )}
        <label className="network-checkbox">
          <input type="checkbox" name="queue" defaultChecked />
          {n("allowQueue")}
        </label>
        {(action.error || workflows.error) && (
          <ErrorBanner error={action.error || workflows.error} />
        )}
        <div className="button-row">
          <button
            className="button primary"
            disabled={action.isPending || !eligible.length}
          >
            {n("submit")}
          </button>
        </div>
      </form>
    </section>
  );
}

function Models({ executors }: { executors: Resources["executors"] }) {
  const [executor, setExecutor] = useState("");
  const query = useQuery({
    queryKey: ["compute", "models", executor],
    queryFn: ({ signal }) =>
      api<Model[]>(root + "/executors/" + executor + "/models", { signal }),
    enabled: !!executor,
    refetchInterval: 6000,
  });
  return (
    <section className="panel editor">
      <h2>{n("catalog")}</h2>
      <label className="network-assignment">
        {n("executor")}
        <select
          value={executor}
          onChange={(event) => setExecutor(event.target.value)}
        >
          <option value="">—</option>
          {executors
            .filter((item) => item.kind === "llama" || item.kind === "lmstudio")
            .map((item) => (
              <option key={item.id}>{item.id}</option>
            ))}
        </select>
      </label>
      {query.isError && <ErrorBanner error={query.error} />}
      <ul className="ai-list">
        {query.data?.map((model) => (
          <li key={model.name}>
            <strong>{model.name}</strong>
            <span>
              {n(model.state)}
              {model.owned ? " · " + n("owned") : ""}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}

function WorkflowResults({ run }: { run: string }) {
  const path = "/ai/comfy/runs/" + run;
  const details = useQuery({
    queryKey: ["compute", "workflow", run],
    queryFn: ({ signal }) => api<Api["RunView"]>(path, { signal }),
    refetchInterval: (query) =>
      ["queued", "submitting", "submitted", "running"].includes(
        query.state.data?.state ?? "queued",
      )
        ? 1500
        : false,
  });
  return (
    <>
      {details.isError && <ErrorBanner error={details.error} />}
      {details.data?.artifacts.map((artifact, index) => (
        <a key={index} href={"/api/v1" + path + "/results/" + index}>
          <img
            src={"/api/v1" + path + "/results/" + index}
            alt={artifact.filename}
            loading="lazy"
          />
        </a>
      ))}
    </>
  );
}

export function Compute({ administrator }: { administrator: boolean }) {
  const cache = useQueryClient();
  const [selection, setSelection] = useState("");
  const fleet = useQuery({
    queryKey: ["compute", "fleet"],
    queryFn: ({ signal }) => api<Resources>(root, { signal }),
    refetchInterval: 5000,
  });
  const history = useQuery({
    queryKey: ["compute", "jobs"],
    queryFn: ({ signal }) => api<Job[]>(root + "/jobs", { signal }),
    refetchInterval: 1200,
  });
  const detail = useQuery({
    queryKey: ["compute", "jobs", selection],
    queryFn: ({ signal }) =>
      api<Api["JobDetail"]>(root + "/jobs/" + selection, { signal }),
    enabled: !!selection,
    refetchInterval: 1100,
  });
  const refresh = () =>
    void cache.invalidateQueries({ queryKey: ["compute", "jobs"] });
  const cancel = useMutation({
    mutationFn: (id: string) =>
      api<Job>(root + "/jobs/" + id + "/cancel", { method: "POST" }),
    onSuccess: refresh,
  });
  if (fleet.isError) return <ErrorBanner error={fleet.error} />;
  if (!fleet.data) return <p role="status">{t("loading")}</p>;
  const selected = detail.data;
  return (
    <>
      <div className="ai-grid">
        <Devices devices={fleet.data.devices} />
        {fleet.data.executors.length ? (
          <Submit
            administrator={administrator}
            executors={fleet.data.executors}
            onQueued={(id) => {
              setSelection(id);
              refresh();
            }}
          />
        ) : (
          <p className="panel editor">{n("noExecutors")}</p>
        )}
      </div>
      {fleet.data.executors.some(
        (item) => item.kind === "llama" || item.kind === "lmstudio",
      ) && <Models executors={fleet.data.executors} />}
      <MetricHistoryPanel mode="gpu" />
      <section className="panel editor">
        <h2>{n("tasks")}</h2>
        {(history.error || detail.error || cancel.error) && (
          <ErrorBanner error={history.error || detail.error || cancel.error} />
        )}
        <ul className="ai-list">
          {history.data?.map((job) => (
            <li key={job.id}>
              <div>
                <strong>
                  {n(job.task_type)} · {job.model ?? job.compute.toUpperCase()}
                </strong>
                <small>
                  {n(job.priority)} · {n(job.state)}
                  {job.message ? " · " + n(job.message) : ""}
                </small>
              </div>
              <div className="row-actions">
                <button
                  className="small-button"
                  onClick={() => setSelection(job.id)}
                >
                  {n("result")}
                </button>
                {active(job.state) && job.state !== "canceling" && (
                  <button
                    className="small-button"
                    disabled={cancel.isPending}
                    onClick={() => cancel.mutate(job.id)}
                  >
                    {t("cancel")}
                  </button>
                )}
              </div>
            </li>
          ))}
        </ul>
        {selected && (
          <div className="network-diff" role="status">
            <strong>
              {selected.id} · {n(selected.state)}
            </strong>
            <p>
              {selected.executor_id ?? "—"}
              {selected.message && " · " + n(selected.message)}
            </p>
            {!active(selected.state) && selected.held && <p>{n("held")}</p>}
            {selected.comfy_run_id &&
              (administrator ? (
                <a href={"/workflows?run=" + selected.comfy_run_id}>
                  {n("images")}
                </a>
              ) : (
                <WorkflowResults run={selected.comfy_run_id} />
              ))}
            {selected.result && (
              <pre>{JSON.stringify(selected.result, null, 2)}</pre>
            )}
          </div>
        )}
      </section>
    </>
  );
}
