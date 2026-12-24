import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import type { FormEvent } from "react";
import type { components } from "@nexus/contracts";
import { api } from "./api";
import { Badge, ErrorBanner } from "./common";
import { language, t } from "./copy";

type Schema = components["schemas"];
type Instance = Schema["LmStudioInstanceView"];
type InstanceInput = Schema["LmStudioInstanceInput"];
type LoadConfig = Schema["LmStudioLoadConfig"];
type Status = Schema["LmStudioStatusView"];
type Model = Schema["LmStudioModelView"];
type LoadResult = Schema["LmStudioLoadResult"];
type Download = Schema["LmStudioDownloadView"];
type ChatResult = Schema["LmStudioChatResult"];
type GatewayStatus = Schema["GatewayStatus"];

const en = {
  instances: "LM Studio instances",
  noInstances: "No LM Studio servers registered.",
  addInstance: "Register LM Studio",
  editInstance: "Edit instance",
  baseUrl: "Server URL",
  baseHint: "Add the server root URL to NEXUS_AI_ALLOWED_BASES first.",
  token: "API token (optional)",
  tokenSaved: "Encrypted token",
  keepToken: "Leave blank to keep the token for the same server address.",
  defaultPreset: "Default load preset",
  contextLength: "Context length",
  evalBatchSize: "Eval batch size",
  flashAttention: "Flash Attention",
  kvOffload: "KV cache on GPU",
  numExperts: "MoE experts",
  triDefault: "Server default",
  triEnabled: "Enabled",
  triDisabled: "Disabled",
  select: "Inspect",
  selected: "Active",
  confirmRemove: "Remove this LM Studio instance and its download history?",
  protocolV1: "Native v1 API",
  protocolV0: "Legacy v0 API",
  protocolOpenAi: "OpenAI-compatible",
  loadedCount: "Loaded instances",
  totalModels: "Local models",
  diskFootprint: "Model storage",
  latency: "Latency",
  refresh: "Refresh",
  models: "Model inventory & lifecycle",
  searchModels: "Filter models by name, architecture, or quantization…",
  filterAll: "All",
  filterLoaded: "Loaded",
  filterLlm: "LLM",
  filterEmbedding: "Embedding",
  noModels: "No models reported by this LM Studio server.",
  noModelMatches: "No models match the current filter.",
  loaded: "Loaded",
  notLoaded: "Not loaded",
  vision: "Vision",
  tools: "Tools",
  maxContext: "Max context",
  loadConfig: "Advanced load",
  loadModel: "Load model",
  loadingModel: "Loading…",
  unload: "Unload",
  unloading: "Unloading…",
  loadedBanner: "Model loaded",
  syncGateway: "Sync to gateway",
  gatewayAlias: "Gateway alias",
  syncedBanner: "Synced to Model gateway as",
  downloads: "Model downloads",
  downloadModel: "Download model",
  downloadIdentifier: "Model identifier or Hugging Face repo",
  quantization: "Quantization (optional)",
  noDownloads: "No model downloads recorded for this instance.",
  downloading: "Downloading",
  paused: "Paused",
  completed: "Completed",
  failed: "Failed",
  already_downloaded: "Already downloaded",
  playground: "Native inference & speed benchmark",
  model: "Model",
  systemPrompt: "System prompt",
  prompt: "Prompt",
  reasoning: "Reasoning effort",
  reasoningAuto: "Model default",
  reasoningOff: "Off",
  reasoningLow: "Low",
  reasoningMedium: "Medium",
  reasoningHigh: "High",
  reasoningOn: "On",
  temperature: "Temperature",
  topP: "Top-P",
  topK: "Top-K",
  minP: "Min-P",
  repeatPenalty: "Repeat penalty",
  maxTokens: "Max output tokens",
  mcpPlugins: "MCP plugin IDs",
  mcpHint: "Comma-separated plugin IDs from mcp.json (e.g. mcp/filesystem)",
  statefulThread: "Continue stateful thread",
  activeThread: "Active thread",
  newThread: "New thread",
  runChat: "Run inference",
  runningChat: "Generating…",
  tokensPerSec: "Speed",
  ttft: "TTFT",
  inputTokens: "Input",
  outputTokens: "Output",
  reasoningTokens: "Reasoning",
  loadTime: "Load time",
  totalTime: "Total",
  reasoningBlock: "Reasoning output",
  toolCallsBlock: "MCP tool calls",
  responseBlock: "Assistant response",
  offlineHint: "Unable to reach LM Studio.",
  v1Required: "Requires LM Studio 0.4.0+ Native v1 API.",
  capListModels: "Models",
  capLoadModel: "Load",
  capUnloadModel: "Unload",
  capDownloadModel: "Download",
  capNativeChat: "Native Chat",
  capStatefulChat: "Stateful",
  capReasoning: "Reasoning",
  capMcpIntegrations: "MCP",
  capRichMetadata: "Metadata",
};

const zh: Record<keyof typeof en, string> = {
  instances: "LM Studio 实例",
  noInstances: "尚未注册 LM Studio 服务器。",
  addInstance: "注册 LM Studio",
  editInstance: "编辑实例",
  baseUrl: "服务地址",
  baseHint: "请先将服务根地址加入 NEXUS_AI_ALLOWED_BASES 允许列表。",
  token: "API 令牌（可选）",
  tokenSaved: "令牌已加密",
  keepToken: "服务器地址不变时，留空可保留令牌。",
  defaultPreset: "默认加载预设",
  contextLength: "上下文长度",
  evalBatchSize: "评估批大小",
  flashAttention: "Flash Attention",
  kvOffload: "KV 缓存卸载到 GPU",
  numExperts: "MoE 激活专家数",
  triDefault: "跟随服务端默认",
  triEnabled: "启用",
  triDisabled: "禁用",
  select: "管理",
  selected: "当前",
  confirmRemove: "移除此 LM Studio 实例及其下载记录？",
  protocolV1: "原生 v1 API",
  protocolV0: "旧版 v0 API",
  protocolOpenAi: "OpenAI 兼容模式",
  loadedCount: "已加载实例",
  totalModels: "本地模型",
  diskFootprint: "模型占用空间",
  latency: "延迟",
  refresh: "刷新",
  models: "模型清单与生命周期",
  searchModels: "按名称、架构或量化筛选模型…",
  filterAll: "全部",
  filterLoaded: "已加载",
  filterLlm: "语言模型",
  filterEmbedding: "向量嵌入",
  noModels: "该 LM Studio 服务未返回任何模型。",
  noModelMatches: "没有匹配当前筛选条件的模型。",
  loaded: "已加载",
  notLoaded: "未加载",
  vision: "视觉",
  tools: "工具调用",
  maxContext: "最大上下文",
  loadConfig: "高级加载",
  loadModel: "加载模型",
  loadingModel: "正在加载…",
  unload: "卸载",
  unloading: "正在卸载…",
  loadedBanner: "模型已加载",
  syncGateway: "同步到模型网关",
  gatewayAlias: "网关模型别名",
  syncedBanner: "已同步到模型网关，别名：",
  downloads: "模型下载管理",
  downloadModel: "下载模型",
  downloadIdentifier: "模型标识或 Hugging Face 仓库",
  quantization: "量化规格（可选）",
  noDownloads: "该实例暂无下载任务记录。",
  downloading: "下载中",
  paused: "已暂停",
  completed: "已完成",
  failed: "失败",
  already_downloaded: "本地已存在",
  playground: "原生推理与测速工作台",
  model: "选择模型",
  systemPrompt: "系统提示词",
  prompt: "输入提示词",
  reasoning: "推理强度",
  reasoningAuto: "跟随模型默认",
  reasoningOff: "关闭",
  reasoningLow: "低",
  reasoningMedium: "中",
  reasoningHigh: "高",
  reasoningOn: "开启",
  temperature: "Temperature",
  topP: "Top-P",
  topK: "Top-K",
  minP: "Min-P",
  repeatPenalty: "重复惩罚",
  maxTokens: "最大输出 Token",
  mcpPlugins: "MCP 插件 ID",
  mcpHint: "逗号分隔的 mcp.json 插件 ID（例如 mcp/filesystem）",
  statefulThread: "延续有状态会话线程",
  activeThread: "当前线程",
  newThread: "新建会话",
  runChat: "执行推理",
  runningChat: "正在生成…",
  tokensPerSec: "生成速度",
  ttft: "首 Token",
  inputTokens: "输入",
  outputTokens: "输出",
  reasoningTokens: "推理",
  loadTime: "加载耗时",
  totalTime: "总耗时",
  reasoningBlock: "思考与推理过程",
  toolCallsBlock: "MCP 工具调用",
  responseBlock: "模型回复",
  offlineHint: "无法连接到 LM Studio 服务。",
  v1Required: "需要 LM Studio 0.4.0+ 原生 v1 API。",
  capListModels: "模型列表",
  capLoadModel: "加载控制",
  capUnloadModel: "卸载控制",
  capDownloadModel: "远程下载",
  capNativeChat: "原生对话",
  capStatefulChat: "有状态线程",
  capReasoning: "推理控制",
  capMcpIntegrations: "MCP 工具",
  capRichMetadata: "丰富元数据",
};

const copy = (key: keyof typeof en) => (language === "zh-CN" ? zh : en)[key];

const CAPABILITY_LABELS: Record<string, keyof typeof en> = {
  list_models: "capListModels",
  load_model: "capLoadModel",
  unload_model: "capUnloadModel",
  download_model: "capDownloadModel",
  native_chat: "capNativeChat",
  stateful_chat: "capStatefulChat",
  reasoning: "capReasoning",
  mcp_integrations: "capMcpIntegrations",
  rich_metadata: "capRichMetadata",
};

function formatBytes(bytes: number | null | undefined): string {
  if (bytes == null || bytes < 0) return "—";
  const units = ["B", "KiB", "MiB", "GiB", "TiB"];
  let value = bytes;
  let index = 0;
  while (value >= 1024 && index < units.length - 1) {
    value /= 1024;
    index += 1;
  }
  return (
    new Intl.NumberFormat(language, { maximumFractionDigits: 2 }).format(
      value,
    ) +
    " " +
    units[index]
  );
}

function formatNumber(value: number | null | undefined, digits = 1): string {
  if (value == null) return "—";
  return new Intl.NumberFormat(language, {
    maximumFractionDigits: digits,
  }).format(value);
}

function parseOptionalInt(raw: FormDataEntryValue | null): number | null {
  const text = String(raw ?? "").trim();
  if (!text) return null;
  const parsed = Number(text);
  return Number.isFinite(parsed) ? Math.trunc(parsed) : null;
}

function parseOptionalFloat(raw: FormDataEntryValue | null): number | null {
  const text = String(raw ?? "").trim();
  if (!text) return null;
  const parsed = Number(text);
  return Number.isFinite(parsed) ? parsed : null;
}

function parseTriBool(raw: FormDataEntryValue | null): boolean | null {
  if (raw === "true") return true;
  if (raw === "false") return false;
  return null;
}

function triValue(value: boolean | null | undefined): string {
  if (value === true) return "true";
  if (value === false) return "false";
  return "";
}

function suggestAlias(modelKey: string): string {
  const base = modelKey.split("/").pop() || modelKey;
  const cleaned = base
    .replace(/[^A-Za-z0-9_.-]+/g, "-")
    .replace(/^[^A-Za-z0-9]+/, "");
  return (cleaned || "lmstudio-model").slice(0, 100);
}

function protocolLabel(version: string | null | undefined): string {
  if (version === "v1") return copy("protocolV1");
  if (version === "v0") return copy("protocolV0");
  return copy("protocolOpenAi");
}

function InstancesPanel({
  items,
  selectedId,
  onSelect,
}: {
  items: Instance[];
  selectedId: string;
  onSelect: (id: string) => void;
}) {
  const [editing, setEditing] = useState<Instance | null>(null);
  const client = useQueryClient();
  const action = useMutation({
    mutationFn: ({
      method,
      id,
      body,
    }: {
      method: "POST" | "PUT" | "DELETE";
      id?: string;
      body?: InstanceInput;
    }) =>
      api<Instance | void>("/ai/lmstudio/instances" + (id ? "/" + id : ""), {
        method,
        body,
      }),
    onSuccess: (result, variables) => {
      setEditing(null);
      void client.invalidateQueries({ queryKey: ["lmstudio", "instances"] });
      if (variables.method === "POST" && result && "id" in result) {
        onSelect(result.id);
      } else if (variables.method === "DELETE" && variables.id === selectedId) {
        onSelect("");
      } else if (variables.id) {
        void client.invalidateQueries({
          queryKey: ["lmstudio", "status", variables.id],
        });
      }
    },
  });

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    const token = String(fields.get("api_key") ?? "").trim();
    const default_load_config: LoadConfig = {
      context_length: parseOptionalInt(fields.get("context_length")),
      eval_batch_size: parseOptionalInt(fields.get("eval_batch_size")),
      flash_attention: parseTriBool(fields.get("flash_attention")),
      offload_kv_cache_to_gpu: parseTriBool(
        fields.get("offload_kv_cache_to_gpu"),
      ),
      num_experts: parseOptionalInt(fields.get("num_experts")),
    };
    const body: InstanceInput = {
      name: String(fields.get("name")),
      base_url: String(fields.get("base_url")),
      default_load_config,
      ...(token ? { api_key: token } : {}),
    };
    action.mutate(
      {
        method: editing ? "PUT" : "POST",
        id: editing?.id,
        body,
      },
      {
        onSuccess: () => {
          if (!editing) form.reset();
        },
      },
    );
  }

  return (
    <section className="panel editor">
      <h2>{copy("instances")}</h2>
      {items.length === 0 ? (
        <p className="muted">{copy("noInstances")}</p>
      ) : (
        <ul className="ai-list">
          {items.map((item) => {
            const active = item.id === selectedId;
            return (
              <li key={item.id}>
                <div>
                  <strong>{item.name}</strong>
                  <small>{item.base_url}</small>
                </div>
                <div className="row-actions">
                  {item.has_api_key && <Badge>{copy("tokenSaved")}</Badge>}
                  <button
                    type="button"
                    className={
                      active ? "small-button lms-active-btn" : "small-button"
                    }
                    onClick={() => onSelect(item.id)}
                  >
                    {copy(active ? "selected" : "select")}
                  </button>
                  <button
                    type="button"
                    className="small-button"
                    onClick={() => setEditing(item)}
                  >
                    {t("edit")}
                  </button>
                  <button
                    type="button"
                    className="small-button"
                    disabled={action.isPending}
                    onClick={() => {
                      if (window.confirm(copy("confirmRemove")))
                        action.mutate({ method: "DELETE", id: item.id });
                    }}
                  >
                    {t("remove")}
                  </button>
                </div>
              </li>
            );
          })}
        </ul>
      )}
      <form
        key={editing?.id ?? "new-lms"}
        className="ai-form"
        onSubmit={submit}
      >
        <div className="fields">
          <label>
            {t("name")}
            <input
              name="name"
              required
              maxLength={100}
              defaultValue={editing?.name ?? ""}
              placeholder="Local LM Studio"
            />
          </label>
          <label>
            {copy("baseUrl")}
            <input
              name="base_url"
              type="url"
              required
              defaultValue={editing?.base_url ?? ""}
              placeholder="http://127.0.0.1:1234"
            />
            <small className="muted">{copy("baseHint")}</small>
          </label>
          <label>
            {copy("token")}
            <input
              name="api_key"
              type="password"
              autoComplete="new-password"
              maxLength={4096}
            />
            {editing?.has_api_key && (
              <small className="muted">{copy("keepToken")}</small>
            )}
          </label>
        </div>
        <details className="lms-preset-details">
          <summary>{copy("defaultPreset")}</summary>
          <div className="fields">
            <label>
              {copy("contextLength")}
              <input
                name="context_length"
                type="number"
                min={128}
                max={2097152}
                defaultValue={editing?.default_load_config.context_length ?? ""}
                placeholder="8192"
              />
            </label>
            <label>
              {copy("evalBatchSize")}
              <input
                name="eval_batch_size"
                type="number"
                min={1}
                max={65536}
                defaultValue={
                  editing?.default_load_config.eval_batch_size ?? ""
                }
                placeholder="512"
              />
            </label>
            <label>
              {copy("flashAttention")}
              <select
                name="flash_attention"
                defaultValue={triValue(
                  editing?.default_load_config.flash_attention,
                )}
              >
                <option value="">{copy("triDefault")}</option>
                <option value="true">{copy("triEnabled")}</option>
                <option value="false">{copy("triDisabled")}</option>
              </select>
            </label>
            <label>
              {copy("kvOffload")}
              <select
                name="offload_kv_cache_to_gpu"
                defaultValue={triValue(
                  editing?.default_load_config.offload_kv_cache_to_gpu,
                )}
              >
                <option value="">{copy("triDefault")}</option>
                <option value="true">{copy("triEnabled")}</option>
                <option value="false">{copy("triDisabled")}</option>
              </select>
            </label>
            <label>
              {copy("numExperts")}
              <input
                name="num_experts"
                type="number"
                min={1}
                max={256}
                defaultValue={editing?.default_load_config.num_experts ?? ""}
              />
            </label>
          </div>
        </details>
        {action.isError && <ErrorBanner error={action.error} />}
        <div className="button-row">
          <button className="button primary" disabled={action.isPending}>
            {editing ? t("save") : copy("addInstance")}
          </button>
          {editing && (
            <button
              type="button"
              className="button"
              onClick={() => setEditing(null)}
            >
              {t("cancel")}
            </button>
          )}
        </div>
      </form>
    </section>
  );
}

function ModelInventory({
  instance,
  status,
  gatewayEnabled,
  onSelectForChat,
}: {
  instance: Instance;
  status: Status;
  gatewayEnabled: boolean;
  onSelectForChat: (modelKey: string) => void;
}) {
  const [search, setSearch] = useState("");
  const [filter, setFilter] = useState<"all" | "loaded" | "llm" | "embedding">(
    "all",
  );
  const [expandedLoad, setExpandedLoad] = useState<string | null>(null);
  const [expandedSync, setExpandedSync] = useState<string | null>(null);
  const [lastLoaded, setLastLoaded] = useState<LoadResult | null>(null);
  const [lastSynced, setLastSynced] = useState<string>("");
  const client = useQueryClient();

  const canLoad = status.capabilities.includes("load_model");
  const canUnload = status.capabilities.includes("unload_model");
  const canChat = status.capabilities.includes("native_chat");

  const loadMutation = useMutation({
    mutationFn: (body: Schema["LmStudioLoadInput"]) =>
      api<LoadResult>(`/ai/lmstudio/instances/${instance.id}/models/load`, {
        method: "POST",
        body,
        timeoutMs: 120000,
      }),
    onSuccess: (result) => {
      setLastLoaded(result);
      setExpandedLoad(null);
      void client.invalidateQueries({
        queryKey: ["lmstudio", "status", instance.id],
      });
    },
  });

  const unloadMutation = useMutation({
    mutationFn: (instanceId: string) =>
      api<Schema["LmStudioUnloadResult"]>(
        `/ai/lmstudio/instances/${instance.id}/models/unload`,
        {
          method: "POST",
          body: { instance_id: instanceId },
          timeoutMs: 60000,
        },
      ),
    onSuccess: () => {
      void client.invalidateQueries({
        queryKey: ["lmstudio", "status", instance.id],
      });
    },
  });

  const syncMutation = useMutation({
    mutationFn: (body: Schema["LmStudioSyncGatewayInput"]) =>
      api<Schema["ModelView"]>(
        `/ai/lmstudio/instances/${instance.id}/sync-gateway`,
        { method: "POST", body },
      ),
    onSuccess: (created) => {
      setLastSynced(created.name);
      setExpandedSync(null);
      void client.invalidateQueries({ queryKey: ["ai", "/models"] });
      void client.invalidateQueries({ queryKey: ["ai", "/providers"] });
    },
  });

  const needle = search.trim().toLowerCase();
  const filtered = status.models.filter((model) => {
    if (filter === "loaded" && model.loaded_instances.length === 0)
      return false;
    if (filter === "llm" && model.model_type === "embedding") return false;
    if (filter === "embedding" && model.model_type !== "embedding")
      return false;
    if (!needle) return true;
    return [
      model.display_name,
      model.key,
      model.architecture ?? "",
      model.quantization ?? "",
      model.publisher ?? "",
      model.format ?? "",
    ]
      .join(" ")
      .toLowerCase()
      .includes(needle);
  });

  function submitLoad(model: Model, event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    loadMutation.mutate({
      model: model.key,
      context_length: parseOptionalInt(fields.get("context_length")),
      eval_batch_size: parseOptionalInt(fields.get("eval_batch_size")),
      flash_attention: parseTriBool(fields.get("flash_attention")),
      offload_kv_cache_to_gpu: parseTriBool(
        fields.get("offload_kv_cache_to_gpu"),
      ),
      num_experts: parseOptionalInt(fields.get("num_experts")),
      use_instance_defaults: false,
    });
  }

  function submitSync(model: Model, event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    syncMutation.mutate({
      model_key: model.key,
      alias: String(fields.get("alias") ?? "").trim(),
    });
  }

  return (
    <section className="panel editor">
      <div className="section-header">
        <h2>{copy("models")}</h2>
        <div className="segmented" role="group" aria-label={copy("models")}>
          {(
            [
              ["all", "filterAll"],
              ["loaded", "filterLoaded"],
              ["llm", "filterLlm"],
              ["embedding", "filterEmbedding"],
            ] as const
          ).map(([value, labelKey]) => (
            <button
              key={value}
              type="button"
              aria-pressed={filter === value}
              onClick={() => setFilter(value)}
            >
              {copy(labelKey)}
            </button>
          ))}
        </div>
      </div>

      <input
        type="search"
        value={search}
        onChange={(event) => setSearch(event.target.value)}
        placeholder={copy("searchModels")}
        aria-label={copy("searchModels")}
      />

      {(loadMutation.error || unloadMutation.error || syncMutation.error) && (
        <ErrorBanner
          error={
            loadMutation.error || unloadMutation.error || syncMutation.error
          }
        />
      )}

      {lastLoaded && (
        <div className="ai-result" role="status">
          <Badge tone="good">{copy("loadedBanner")}</Badge>{" "}
          <span className="mono">{lastLoaded.instance_id}</span>
          {lastLoaded.load_time_seconds != null && (
            <span> · {formatNumber(lastLoaded.load_time_seconds, 2)} s</span>
          )}
          {lastLoaded.load_config.context_length != null && (
            <span>
              {" "}
              · ctx {formatNumber(lastLoaded.load_config.context_length, 0)}
            </span>
          )}
        </div>
      )}

      {lastSynced && (
        <div className="ai-result" role="status">
          <Badge tone="good">{copy("syncGateway")}</Badge>{" "}
          <span>
            {copy("syncedBanner")} <code>{lastSynced}</code>
          </span>
        </div>
      )}

      {status.models.length === 0 ? (
        <p className="muted">{copy("noModels")}</p>
      ) : filtered.length === 0 ? (
        <p className="muted">{copy("noModelMatches")}</p>
      ) : (
        <div className="lms-model-list">
          {filtered.map((model) => {
            const isLoaded = model.loaded_instances.length > 0;
            const loadOpen = expandedLoad === model.key;
            const syncOpen = expandedSync === model.key;
            return (
              <article className="lms-model-card" key={model.key}>
                <div className="lms-model-head">
                  <div>
                    <div className="lms-model-title">
                      <strong>{model.display_name}</strong>
                      <Badge tone={isLoaded ? "good" : "muted"}>
                        {copy(isLoaded ? "loaded" : "notLoaded")}
                      </Badge>
                      {model.vision && <Badge>{copy("vision")}</Badge>}
                      {model.tool_use && <Badge>{copy("tools")}</Badge>}
                    </div>
                    <small className="mono muted">{model.key}</small>
                  </div>
                  <div className="row-actions">
                    {canChat && model.model_type !== "embedding" && (
                      <button
                        type="button"
                        className="small-button"
                        onClick={() => onSelectForChat(model.key)}
                      >
                        {copy("capNativeChat")}
                      </button>
                    )}
                    {canLoad && (
                      <button
                        type="button"
                        className="small-button"
                        onClick={() =>
                          setExpandedLoad(loadOpen ? null : model.key)
                        }
                      >
                        {copy("loadConfig")}
                      </button>
                    )}
                    {gatewayEnabled && (
                      <button
                        type="button"
                        className="small-button"
                        onClick={() =>
                          setExpandedSync(syncOpen ? null : model.key)
                        }
                      >
                        {copy("syncGateway")}
                      </button>
                    )}
                  </div>
                </div>

                <div className="lms-model-meta muted">
                  {model.format && <span>{model.format.toUpperCase()}</span>}
                  {model.architecture && <span>{model.architecture}</span>}
                  {model.params_string && <span>{model.params_string}</span>}
                  {model.quantization && (
                    <span>
                      {model.quantization}
                      {model.bits_per_weight != null &&
                        ` (${formatNumber(model.bits_per_weight, 1)} bpw)`}
                    </span>
                  )}
                  {model.size_bytes != null && (
                    <span>{formatBytes(model.size_bytes)}</span>
                  )}
                  {model.max_context_length != null && (
                    <span>
                      {copy("maxContext")}{" "}
                      {formatNumber(model.max_context_length, 0)}
                    </span>
                  )}
                </div>

                {model.loaded_instances.length > 0 && (
                  <ul className="lms-instances">
                    {model.loaded_instances.map((loaded) => (
                      <li key={loaded.id} className="lms-instance-row">
                        <div>
                          <code className="mono">{loaded.id}</code>
                          <small className="muted">
                            {loaded.context_length != null &&
                              `ctx ${formatNumber(loaded.context_length, 0)}`}
                            {loaded.eval_batch_size != null &&
                              ` · batch ${loaded.eval_batch_size}`}
                            {loaded.flash_attention === true && " · FA"}
                            {loaded.offload_kv_cache_to_gpu === true &&
                              " · KV→GPU"}
                            {loaded.num_experts != null &&
                              ` · ${loaded.num_experts} experts`}
                          </small>
                        </div>
                        {canUnload && (
                          <button
                            type="button"
                            className="small-button"
                            disabled={unloadMutation.isPending}
                            onClick={() => unloadMutation.mutate(loaded.id)}
                          >
                            {copy(
                              unloadMutation.isPending ? "unloading" : "unload",
                            )}
                          </button>
                        )}
                      </li>
                    ))}
                  </ul>
                )}

                {loadOpen && (
                  <form
                    className="ai-form lms-inline-form"
                    onSubmit={(event) => submitLoad(model, event)}
                  >
                    <div className="fields">
                      <label>
                        {copy("contextLength")}
                        <input
                          name="context_length"
                          type="number"
                          min={128}
                          max={model.max_context_length ?? 2097152}
                          defaultValue={
                            instance.default_load_config.context_length ?? ""
                          }
                          placeholder={String(model.max_context_length ?? 8192)}
                        />
                      </label>
                      <label>
                        {copy("evalBatchSize")}
                        <input
                          name="eval_batch_size"
                          type="number"
                          min={1}
                          max={65536}
                          defaultValue={
                            instance.default_load_config.eval_batch_size ?? ""
                          }
                          placeholder="512"
                        />
                      </label>
                      <label>
                        {copy("flashAttention")}
                        <select
                          name="flash_attention"
                          defaultValue={triValue(
                            instance.default_load_config.flash_attention,
                          )}
                        >
                          <option value="">{copy("triDefault")}</option>
                          <option value="true">{copy("triEnabled")}</option>
                          <option value="false">{copy("triDisabled")}</option>
                        </select>
                      </label>
                      <label>
                        {copy("kvOffload")}
                        <select
                          name="offload_kv_cache_to_gpu"
                          defaultValue={triValue(
                            instance.default_load_config
                              .offload_kv_cache_to_gpu,
                          )}
                        >
                          <option value="">{copy("triDefault")}</option>
                          <option value="true">{copy("triEnabled")}</option>
                          <option value="false">{copy("triDisabled")}</option>
                        </select>
                      </label>
                      <label>
                        {copy("numExperts")}
                        <input
                          name="num_experts"
                          type="number"
                          min={1}
                          max={256}
                          defaultValue={
                            instance.default_load_config.num_experts ?? ""
                          }
                        />
                      </label>
                    </div>
                    <div className="button-row">
                      <button
                        className="button primary compact"
                        disabled={loadMutation.isPending}
                      >
                        {copy(
                          loadMutation.isPending ? "loadingModel" : "loadModel",
                        )}
                      </button>
                      <button
                        type="button"
                        className="button compact"
                        onClick={() => setExpandedLoad(null)}
                      >
                        {t("cancel")}
                      </button>
                    </div>
                  </form>
                )}

                {syncOpen && (
                  <form
                    className="ai-form lms-inline-form"
                    onSubmit={(event) => submitSync(model, event)}
                  >
                    <label>
                      {copy("gatewayAlias")}
                      <input
                        name="alias"
                        required
                        maxLength={100}
                        defaultValue={suggestAlias(model.key)}
                      />
                    </label>
                    <div className="button-row">
                      <button
                        className="button primary compact"
                        disabled={syncMutation.isPending}
                      >
                        {copy("syncGateway")}
                      </button>
                      <button
                        type="button"
                        className="button compact"
                        onClick={() => setExpandedSync(null)}
                      >
                        {t("cancel")}
                      </button>
                    </div>
                  </form>
                )}
              </article>
            );
          })}
        </div>
      )}
    </section>
  );
}

function DownloadsPanel({
  instanceId,
  enabled,
}: {
  instanceId: string;
  enabled: boolean;
}) {
  const client = useQueryClient();
  const downloads = useQuery({
    queryKey: ["lmstudio", "downloads", instanceId],
    queryFn: ({ signal }) =>
      api<Download[]>(`/ai/lmstudio/instances/${instanceId}/downloads`, {
        signal,
      }),
    enabled,
    refetchInterval: (query) =>
      query.state.data?.some(
        (item) => item.status === "downloading" || item.status === "paused",
      )
        ? 2500
        : false,
  });

  const startDownload = useMutation({
    mutationFn: (body: Schema["LmStudioDownloadInput"]) =>
      api<Download>(`/ai/lmstudio/instances/${instanceId}/downloads`, {
        method: "POST",
        body,
      }),
    onSuccess: () => {
      void client.invalidateQueries({
        queryKey: ["lmstudio", "downloads", instanceId],
      });
      void client.invalidateQueries({
        queryKey: ["lmstudio", "status", instanceId],
      });
    },
  });

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    const quant = String(fields.get("quantization") ?? "").trim();
    startDownload.mutate({
      model: String(fields.get("model") ?? "").trim(),
      ...(quant ? { quantization: quant } : {}),
    });
    form.reset();
  }

  return (
    <section className="panel editor">
      <h2>{copy("downloads")}</h2>
      {!enabled ? (
        <p className="muted">{copy("v1Required")}</p>
      ) : (
        <>
          <form className="ai-form" onSubmit={submit}>
            <div className="fields">
              <label>
                {copy("downloadIdentifier")}
                <input
                  name="model"
                  required
                  maxLength={240}
                  placeholder="ibm/granite-4-micro"
                />
              </label>
              <label>
                {copy("quantization")}
                <input
                  name="quantization"
                  maxLength={64}
                  placeholder="Q4_K_M"
                />
              </label>
            </div>
            {(startDownload.error || downloads.error) && (
              <ErrorBanner error={startDownload.error || downloads.error} />
            )}
            <div className="button-row">
              <button
                className="button primary"
                disabled={startDownload.isPending}
              >
                {copy("downloadModel")}
              </button>
            </div>
          </form>

          {!downloads.data?.length ? (
            <p className="muted">{copy("noDownloads")}</p>
          ) : (
            <ul className="ai-list">
              {downloads.data.map((item) => {
                const percent =
                  item.total_size_bytes &&
                  item.downloaded_bytes != null &&
                  item.total_size_bytes > 0
                    ? Math.min(
                        100,
                        (item.downloaded_bytes / item.total_size_bytes) * 100,
                      )
                    : item.status === "completed" ||
                        item.status === "already_downloaded"
                      ? 100
                      : 0;
                const statusKey = (
                  [
                    "downloading",
                    "paused",
                    "completed",
                    "failed",
                    "already_downloaded",
                  ] as const
                ).find((entry) => entry === item.status);
                return (
                  <li key={item.id} className="lms-download-item">
                    <div className="lms-download-head">
                      <div>
                        <strong>{item.model}</strong>
                        <small className="muted">
                          {item.quantization ? `${item.quantization} · ` : ""}
                          {item.downloaded_bytes != null &&
                          item.total_size_bytes != null
                            ? `${formatBytes(item.downloaded_bytes)} / ${formatBytes(item.total_size_bytes)}`
                            : formatBytes(item.total_size_bytes)}
                          {item.bytes_per_second != null &&
                            item.status === "downloading" &&
                            ` · ${formatBytes(item.bytes_per_second)}/s`}
                        </small>
                      </div>
                      <Badge
                        tone={
                          item.status === "completed" ||
                          item.status === "already_downloaded"
                            ? "good"
                            : item.status === "failed"
                              ? "bad"
                              : "warn"
                        }
                      >
                        {statusKey ? copy(statusKey) : item.status}
                      </Badge>
                    </div>
                    <meter
                      className="lms-progress"
                      value={percent}
                      max={100}
                      aria-label={item.model}
                    />
                  </li>
                );
              })}
            </ul>
          )}
        </>
      )}
    </section>
  );
}

function PlaygroundPanel({
  instanceId,
  status,
  selectedModel,
  onModelChange,
}: {
  instanceId: string;
  status: Status;
  selectedModel: string;
  onModelChange: (modelKey: string) => void;
}) {
  const [threadId, setThreadId] = useState<string | null>(null);
  const [result, setResult] = useState<ChatResult | null>(null);

  const canChat = status.capabilities.includes("native_chat");
  const canStateful = status.capabilities.includes("stateful_chat");
  const canReasoning = status.capabilities.includes("reasoning");
  const canMcp = status.capabilities.includes("mcp_integrations");

  const chatModels = status.models.filter(
    (item) => item.model_type !== "embedding",
  );
  const effectiveModel =
    chatModels.find((item) => item.key === selectedModel)?.key ??
    chatModels.find((item) => item.loaded_instances.length > 0)?.key ??
    chatModels[0]?.key ??
    "";

  const chatMutation = useMutation({
    mutationFn: (body: Schema["LmStudioChatInput"]) =>
      api<ChatResult>(`/ai/lmstudio/instances/${instanceId}/chat`, {
        method: "POST",
        body,
        timeoutMs: 120000,
      }),
    onSuccess: (response, requestBody) => {
      setResult(response);
      if (requestBody.store && response.response_id) {
        setThreadId(response.response_id);
      } else if (!requestBody.store) {
        setThreadId(null);
      }
    },
  });

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const store = canStateful && fields.has("store");
    const reasoningRaw = String(fields.get("reasoning") ?? "");
    const pluginsRaw = String(fields.get("mcp_plugins") ?? "");
    const mcpPlugins = pluginsRaw
      .split(",")
      .map((entry) => entry.trim())
      .filter(Boolean);
    const body: Schema["LmStudioChatInput"] = {
      model: String(fields.get("model") || effectiveModel),
      prompt: String(fields.get("prompt") ?? "").trim(),
      system_prompt: String(fields.get("system_prompt") ?? "").trim() || null,
      previous_response_id: store ? threadId : null,
      reasoning:
        canReasoning && reasoningRaw
          ? (reasoningRaw as Schema["LmStudioChatInput"]["reasoning"])
          : null,
      temperature: parseOptionalFloat(fields.get("temperature")),
      top_p: parseOptionalFloat(fields.get("top_p")),
      top_k: parseOptionalInt(fields.get("top_k")),
      min_p: parseOptionalFloat(fields.get("min_p")),
      repeat_penalty: parseOptionalFloat(fields.get("repeat_penalty")),
      max_output_tokens: parseOptionalInt(fields.get("max_output_tokens")),
      context_length: parseOptionalInt(fields.get("context_length")),
      store,
      mcp_plugins: canMcp ? mcpPlugins : [],
    };
    chatMutation.mutate(body);
  }

  return (
    <section className="panel editor">
      <div className="section-header">
        <h2>{copy("playground")}</h2>
        {threadId && (
          <div className="row-actions">
            <Badge tone="good">
              {copy("activeThread")}: {threadId.slice(0, 14)}…
            </Badge>
            <button
              type="button"
              className="small-button"
              onClick={() => setThreadId(null)}
            >
              {copy("newThread")}
            </button>
          </div>
        )}
      </div>

      {!canChat ? (
        <p className="muted">{copy("v1Required")}</p>
      ) : (
        <>
          <form className="ai-form" onSubmit={submit}>
            <div className="fields">
              <label>
                {copy("model")}
                <select
                  name="model"
                  value={effectiveModel}
                  onChange={(event) => {
                    onModelChange(event.target.value);
                    setThreadId(null);
                  }}
                  required
                >
                  {chatModels.map((item) => (
                    <option key={item.key} value={item.key}>
                      {item.display_name}
                      {item.loaded_instances.length > 0 ? " ●" : ""}
                    </option>
                  ))}
                </select>
              </label>
              {canReasoning && (
                <label>
                  {copy("reasoning")}
                  <select name="reasoning" defaultValue="">
                    <option value="">{copy("reasoningAuto")}</option>
                    <option value="off">{copy("reasoningOff")}</option>
                    <option value="low">{copy("reasoningLow")}</option>
                    <option value="medium">{copy("reasoningMedium")}</option>
                    <option value="high">{copy("reasoningHigh")}</option>
                    <option value="on">{copy("reasoningOn")}</option>
                  </select>
                </label>
              )}
              <label>
                {copy("temperature")}
                <input
                  name="temperature"
                  type="number"
                  step="0.05"
                  min={0}
                  max={2}
                  defaultValue="0.7"
                />
              </label>
              <label>
                {copy("maxTokens")}
                <input
                  name="max_output_tokens"
                  type="number"
                  min={1}
                  max={32768}
                  defaultValue="512"
                />
              </label>
            </div>

            <label>
              {copy("systemPrompt")}
              <input
                name="system_prompt"
                maxLength={8000}
                placeholder="You are a concise engineering assistant."
              />
            </label>

            <label className="ai-json">
              {copy("prompt")}
              <textarea
                name="prompt"
                rows={4}
                required
                maxLength={32000}
                placeholder="Write a short haiku about local AI inference."
              />
            </label>

            <details className="lms-preset-details">
              <summary>{copy("loadConfig")}</summary>
              <div className="fields">
                <label>
                  {copy("topP")}
                  <input
                    name="top_p"
                    type="number"
                    step="0.05"
                    min={0}
                    max={1}
                  />
                </label>
                <label>
                  {copy("topK")}
                  <input name="top_k" type="number" min={1} max={1000} />
                </label>
                <label>
                  {copy("minP")}
                  <input
                    name="min_p"
                    type="number"
                    step="0.01"
                    min={0}
                    max={1}
                  />
                </label>
                <label>
                  {copy("repeatPenalty")}
                  <input
                    name="repeat_penalty"
                    type="number"
                    step="0.05"
                    min={0.5}
                    max={2.5}
                  />
                </label>
                <label>
                  {copy("contextLength")}
                  <input
                    name="context_length"
                    type="number"
                    min={128}
                    max={2097152}
                  />
                </label>
                {canMcp && (
                  <label>
                    {copy("mcpPlugins")}
                    <input
                      name="mcp_plugins"
                      placeholder="mcp/filesystem"
                      maxLength={512}
                    />
                    <small className="muted">{copy("mcpHint")}</small>
                  </label>
                )}
              </div>
            </details>

            {canStateful && (
              <label className="network-checkbox">
                <input type="checkbox" name="store" defaultChecked />
                {copy("statefulThread")}
              </label>
            )}

            {chatMutation.isError && <ErrorBanner error={chatMutation.error} />}

            <div className="button-row">
              <button
                className="button primary"
                disabled={chatMutation.isPending || !effectiveModel}
              >
                {copy(chatMutation.isPending ? "runningChat" : "runChat")}
              </button>
            </div>
          </form>

          {result && (
            <div className="lms-output" role="status">
              <div className="lms-telemetry">
                <div>
                  <small className="muted">{copy("tokensPerSec")}</small>
                  <strong>
                    {result.stats.tokens_per_second != null
                      ? `${formatNumber(result.stats.tokens_per_second, 1)} tok/s`
                      : "—"}
                  </strong>
                </div>
                <div>
                  <small className="muted">{copy("ttft")}</small>
                  <strong>
                    {result.stats.time_to_first_token_seconds != null
                      ? `${formatNumber(result.stats.time_to_first_token_seconds * 1000, 0)} ms`
                      : "—"}
                  </strong>
                </div>
                <div>
                  <small className="muted">{copy("inputTokens")}</small>
                  <strong>{result.stats.input_tokens ?? "—"}</strong>
                </div>
                <div>
                  <small className="muted">{copy("outputTokens")}</small>
                  <strong>{result.stats.total_output_tokens ?? "—"}</strong>
                </div>
                {result.stats.reasoning_output_tokens != null && (
                  <div>
                    <small className="muted">{copy("reasoningTokens")}</small>
                    <strong>{result.stats.reasoning_output_tokens}</strong>
                  </div>
                )}
                {result.stats.model_load_time_seconds != null && (
                  <div>
                    <small className="muted">{copy("loadTime")}</small>
                    <strong>
                      {formatNumber(result.stats.model_load_time_seconds, 2)} s
                    </strong>
                  </div>
                )}
                <div>
                  <small className="muted">{copy("totalTime")}</small>
                  <strong>{result.duration_ms} ms</strong>
                </div>
              </div>

              {result.reasoning && (
                <details className="lms-reasoning">
                  <summary>{copy("reasoningBlock")}</summary>
                  <pre>{result.reasoning}</pre>
                </details>
              )}

              {result.tool_calls.length > 0 && (
                <div className="lms-tools">
                  <small className="muted">{copy("toolCallsBlock")}</small>
                  <div className="lms-caps">
                    {result.tool_calls.map((call, index) => (
                      <Badge key={`${call.tool}-${index}`}>
                        {call.provider
                          ? `${call.provider}:${call.tool}`
                          : call.tool}
                      </Badge>
                    ))}
                  </div>
                </div>
              )}

              <div>
                <small className="muted">
                  {copy("responseBlock")} ·{" "}
                  <code className="mono">{result.model_instance_id}</code>
                </small>
                <pre className="lms-answer">{result.content}</pre>
              </div>
            </div>
          )}
        </>
      )}
    </section>
  );
}

export function LmStudio() {
  const [pickedId, setPickedId] = useState("");
  const [chatModel, setChatModel] = useState("");
  const client = useQueryClient();

  const instances = useQuery({
    queryKey: ["lmstudio", "instances"],
    queryFn: ({ signal }) =>
      api<Instance[]>("/ai/lmstudio/instances", { signal }),
  });

  const gateway = useQuery({
    queryKey: ["ai", "/gateway"],
    queryFn: ({ signal }) => api<GatewayStatus>("/ai/gateway", { signal }),
  });

  const selected =
    instances.data?.find((item) => item.id === pickedId) ??
    instances.data?.[0] ??
    null;

  const status = useQuery({
    queryKey: ["lmstudio", "status", selected?.id],
    queryFn: ({ signal }) =>
      api<Status>(`/ai/lmstudio/instances/${selected?.id}/status`, { signal }),
    enabled: Boolean(selected?.id),
    refetchInterval: 10000,
  });

  return (
    <>
      {instances.isError && <ErrorBanner error={instances.error} />}
      {instances.isPending && (
        <p role="status" className="muted">
          {t("loading")}
        </p>
      )}
      {instances.data && (
        <InstancesPanel
          items={instances.data}
          selectedId={selected?.id ?? ""}
          onSelect={(id) => {
            setPickedId(id);
            setChatModel("");
          }}
        />
      )}

      {selected && status.isError && <ErrorBanner error={status.error} />}

      {selected && status.data && (
        <>
          <section
            className="status-hero lms-hero"
            data-tone={status.data.online ? "good" : "bad"}
          >
            <div className="status-hero-main">
              <span className="status-dot" aria-hidden="true" />
              <div>
                <h2>{selected.name}</h2>
                <p className="muted">
                  {selected.base_url}
                  {status.data.online && status.data.api_version
                    ? ` · ${protocolLabel(status.data.api_version)}`
                    : ""}
                  {!status.data.online &&
                    ` · ${status.data.error_message || copy("offlineHint")}`}
                </p>
              </div>
            </div>
            <div className="status-hero-controls">
              <Badge tone={status.data.online ? "good" : "bad"}>
                {t(status.data.online ? "online" : "offline")}
              </Badge>
              <button
                type="button"
                className="button compact"
                disabled={status.isFetching}
                onClick={() =>
                  void client.invalidateQueries({
                    queryKey: ["lmstudio", "status", selected.id],
                  })
                }
              >
                {copy("refresh")}
              </button>
            </div>
          </section>

          {status.data.online && (
            <>
              <section className="status-kpi-grid lms-kpis">
                <article className="status-kpi">
                  <small className="muted">{copy("loadedCount")}</small>
                  <p className="resource-value">{status.data.loaded_count}</p>
                </article>
                <article className="status-kpi">
                  <small className="muted">{copy("totalModels")}</small>
                  <p className="resource-value">{status.data.total_models}</p>
                </article>
                <article className="status-kpi">
                  <small className="muted">{copy("diskFootprint")}</small>
                  <p className="resource-value">
                    {formatBytes(status.data.total_size_bytes)}
                  </p>
                </article>
                <article className="status-kpi">
                  <small className="muted">{copy("latency")}</small>
                  <p className="resource-value">
                    {status.data.latency_ms != null
                      ? `${status.data.latency_ms} ms`
                      : "—"}
                  </p>
                </article>
              </section>

              <div className="lms-caps" aria-label="LM Studio capabilities">
                {status.data.capabilities.map((cap) => (
                  <Badge key={cap}>
                    {CAPABILITY_LABELS[cap]
                      ? copy(CAPABILITY_LABELS[cap])
                      : cap}
                  </Badge>
                ))}
              </div>

              <ModelInventory
                key={selected.id}
                instance={selected}
                status={status.data}
                gatewayEnabled={Boolean(gateway.data?.enabled)}
                onSelectForChat={(modelKey) => setChatModel(modelKey)}
              />

              <div className="ai-grid">
                <DownloadsPanel
                  key={`downloads-${selected.id}`}
                  instanceId={selected.id}
                  enabled={status.data.capabilities.includes("download_model")}
                />
                <PlaygroundPanel
                  key={`chat-${selected.id}`}
                  instanceId={selected.id}
                  status={status.data}
                  selectedModel={chatModel}
                  onModelChange={setChatModel}
                />
              </div>
            </>
          )}
        </>
      )}
    </>
  );
}
