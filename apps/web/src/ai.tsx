import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import type { FormEvent } from "react";
import type { components } from "@nexus/contracts";
import { api } from "./api";
import { Badge, ErrorBanner } from "./common";
import { t, useLanguage } from "./copy";

type Schema = components["schemas"];
type Provider = Schema["ProviderView"];
type ProviderKind = Schema["ProviderInput"]["kind"];
type Model = Schema["ModelView"];
type Credential = Schema["KeyView"];
type Issued = Schema["IssuedKey"];
type ModelTest = Schema["TestResult"];
type Usage = Schema["UsageGroup"];
type UsageTrends = Schema["UsageTrendsView"];
type GatewayStatus = Schema["GatewayStatus"];

const en = {
  endpoint: "OpenAI-compatible endpoint",
  dockerEndpoint: "Clients on the Compose network",
  enabled: "Gateway enabled",
  disabled: "Gateway disabled",
  disabledTitle: "LiteLLM gateway backend is not connected",
  disabledHint:
    "Start Nexus with compose.ai.yaml or configure NEXUS_LITELLM_URL and NEXUS_LITELLM_KEY to register routes and serve /llm/v1 requests. You can still pre-configure providers and application keys below.",
  stepGateway: "Gateway runtime",
  stepGatewayReady: "LiteLLM connected",
  stepGatewayPending: "Configure NEXUS_LITELLM_URL",
  stepProviders: "Providers",
  stepModels: "Model routes",
  stepKeys: "Application keys",
  configuredCount: (n: number) => `${n} configured`,
  activeCount: (n: number) => `${n} active`,
  noneYet: "Not configured",
  providers: "Providers",
  kind: "Provider type",
  base: "API base URL",
  baseOptional: "API base URL (optional)",
  key: "Provider API key",
  keyOptional: "Provider API key (optional)",
  saved: "Encrypted key",
  models: "Model routes",
  alias: "Model alias",
  upstream: "Upstream model ID",
  provider: "Provider",
  test: "Test connection",
  keys: "Application keys",
  create: "Create key",
  revoke: "Revoke",
  revoked: "Revoked",
  valid: "Active",
  once: "Copy this key now. It is shown once.",
  dismiss: "Dismiss key",
  copy: "Copy",
  copied: "Copied",
  copyAlias: "Copy alias",
  clients: "Client setup",
  quickTest: "Quick test (curl)",
  usage: "Token usage",
  input: "Input tokens",
  output: "Output tokens",
  count: "Requests",
  errors: "Failures",
  latency: "Mean latency",
  ttft: "First token",
  newProvider: "Add provider",
  newModel: "Register model",
  editingProvider: "Editing provider",
  editingModel: "Editing route policy",
  editingKey: "Editing key quota",
  edit: "Edit",
  remove: "Remove",
  ready: "Connection succeeded",
  keepKey:
    "Leave blank to keep the key for the same provider type and API base.",
  noUsage: "No model requests recorded.",
  noModels: "No model routes registered.",
  noProviders: "No providers registered.",
  noKeys: "No application keys created.",
  needGatewayForModels:
    "Enable the LiteLLM gateway to register or test model routes.",
  needProviderForModels:
    "Add at least one provider on the left before registering a model route.",
  allowlistLabel: "Allowlisted bases:",
  allowlistEmpty:
    "NEXUS_AI_ALLOWED_BASES is empty. Add your local server URL there before saving.",
  allowlistMismatch:
    "This URL is not in NEXUS_AI_ALLOWED_BASES and will be rejected on save.",
  cloudBaseHint:
    "Leave blank to use the official endpoint. Custom proxy URLs must be listed in NEXUS_AI_ALLOWED_BASES.",
  localKeyHint:
    "Optional for local servers unless token authentication is enabled.",
  cloudKeyHint: "Required for cloud providers. Stored encrypted in Nexus.",
  aliasHint:
    "The model name clients send in API requests (e.g. Open WebUI / SillyTavern).",
  advancedPolicy: "Pricing & fallback routing (optional)",
  fallbackChips: "Add existing route as fallback:",
  providerBoundHint:
    "This provider has registered routes: you can rename it or rotate its API key, but changing type/URL requires removing its routes first.",
  existing:
    "Configure each client with the endpoint above and its own application key.",
  openwebui: "Admin Settings → Connections → OpenAI API",
  sillytavern: "API Connections → Chat Completion → Custom (OpenAI-compatible)",
  codeserver:
    "Use the endpoint and key in an OpenAI-compatible extension or OPENAI_BASE_URL / OPENAI_API_KEY.",
  confirmRemove: "Remove this configuration?",
  inputPrice: "Input USD / 1M tokens",
  outputPrice: "Output USD / 1M tokens",
  fallbacks: "Fallback model aliases (comma-separated)",
  fallbackTag: "Fallback",
  pricingTag: "Pricing",
  editPolicy: "Pricing & fallback",
  dailyTokenLimit: "Daily token limit",
  monthlyTokenLimit: "Monthly token limit",
  dailyBudget: "Daily budget (USD)",
  monthlyBudget: "Monthly budget (USD)",
  editQuota: "Edit quota",
  dailyTokens: "Daily tokens",
  monthlyTokens: "Monthly tokens",
  dailySpend: "Daily spend",
  monthlySpend: "Monthly spend",
  estimatedCost: "Est. cost",
  fallbackHits: "Fallbacks",
  trends: "Cost & usage trends",
  totalCost: "Estimated cost",
  totalTokens: "Total tokens",
  window24h: "24h",
  window7d: "7d",
  window30d: "30d",
  costByModel: "Cost by model",
};

const zh: typeof en = {
  endpoint: "OpenAI 兼容地址",
  dockerEndpoint: "同一 Compose 网络中的客户端",
  enabled: "网关已启用",
  disabled: "网关未启用",
  disabledTitle: "LiteLLM 网关后端尚未连接",
  disabledHint:
    "请使用 compose.ai.yaml 启动，或在环境中配置 NEXUS_LITELLM_URL 与 NEXUS_LITELLM_KEY 后再注册模型路由和对外提供 /llm/v1 接口。你仍可提前配置服务商与应用密钥。",
  stepGateway: "网关运行时",
  stepGatewayReady: "LiteLLM 已连接",
  stepGatewayPending: "待配置 NEXUS_LITELLM_URL",
  stepProviders: "服务商",
  stepModels: "模型路由",
  stepKeys: "应用密钥",
  configuredCount: (n: number) => `已配置 ${n} 个`,
  activeCount: (n: number) => `有效 ${n} 把`,
  noneYet: "尚未配置",
  providers: "服务商",
  kind: "服务商类型",
  base: "API 基础地址",
  baseOptional: "API 基础地址（可选）",
  key: "服务商 API 密钥",
  keyOptional: "服务商 API 密钥（可选）",
  saved: "密钥已加密",
  models: "模型路由",
  alias: "模型别名",
  upstream: "上游模型 ID",
  provider: "服务商",
  test: "测试连接",
  keys: "应用密钥",
  create: "生成密钥",
  revoke: "撤销",
  revoked: "已撤销",
  valid: "有效",
  once: "请立即复制密钥。密钥只显示一次。",
  dismiss: "关闭密钥",
  copy: "复制",
  copied: "已复制",
  copyAlias: "复制别名",
  clients: "客户端配置",
  quickTest: "快速测试（curl）",
  usage: "Token 用量",
  input: "输入 Token",
  output: "输出 Token",
  count: "请求数",
  errors: "失败数",
  latency: "平均延迟",
  ttft: "首 Token 延迟",
  newProvider: "添加服务商",
  newModel: "注册模型",
  editingProvider: "正在编辑服务商",
  editingModel: "正在编辑路由策略",
  editingKey: "正在编辑密钥配额",
  edit: "编辑",
  remove: "移除",
  ready: "连接成功",
  keepKey: "供应商类型和 API 地址不变时，留空可保留密钥。",
  noUsage: "暂无模型请求记录。",
  noModels: "暂无模型路由。",
  noProviders: "暂无服务商。",
  noKeys: "暂无应用密钥。",
  needGatewayForModels: "请先启用 LiteLLM 网关后端后再注册或测试模型路由。",
  needProviderForModels: "请先在左侧添加至少一个服务商，再注册模型路由。",
  allowlistLabel: "已允许地址：",
  allowlistEmpty:
    "NEXUS_AI_ALLOWED_BASES 为空。保存本地/自定义地址前请先在环境变量中添加对应地址。",
  allowlistMismatch:
    "当前地址不在 NEXUS_AI_ALLOWED_BASES 白名单中，保存时会被拒绝。",
  cloudBaseHint:
    "留空默认走官方接口；如需使用自定义反代地址，请先将其加入 NEXUS_AI_ALLOWED_BASES。",
  localKeyHint: "本地服务未开启鉴权时可留空。",
  cloudKeyHint: "云端服务商需要填写 API Key，将在 Nexus 中加密保存。",
  aliasHint: "客户端请求时填写的模型名（如 Open WebUI / SillyTavern 中使用）。",
  advancedPolicy: "单价估算与回退链路（可选）",
  fallbackChips: "点击添加已有路由作为回退：",
  providerBoundHint:
    "该服务商已绑定模型路由：可直接改名或轮换 API 密钥；修改类型或地址需先移除绑定路由。",
  existing:
    "在各客户端中填入上方接口地址，并为每个客户端分别分配独立的应用密钥。",
  openwebui: "管理员设置 → 连接 → OpenAI API",
  sillytavern: "API 连接 → Chat Completion → Custom (OpenAI-compatible)",
  codeserver:
    "在兼容 OpenAI 的扩展里填入地址和密钥，或使用 OPENAI_BASE_URL 和 OPENAI_API_KEY。",
  confirmRemove: "移除此项配置？",
  inputPrice: "输入单价（USD / 百万 Token）",
  outputPrice: "输出单价（USD / 百万 Token）",
  fallbacks: "回退模型别名（逗号分隔）",
  fallbackTag: "回退链路",
  pricingTag: "单价",
  editPolicy: "单价与回退",
  dailyTokenLimit: "日 Token 上限",
  monthlyTokenLimit: "月 Token 上限",
  dailyBudget: "日费用预算（USD）",
  monthlyBudget: "月费用预算（USD）",
  editQuota: "编辑配额",
  dailyTokens: "今日 Token",
  monthlyTokens: "本月 Token",
  dailySpend: "今日费用",
  monthlySpend: "本月费用",
  estimatedCost: "估算费用",
  fallbackHits: "回退次数",
  trends: "费用与用量趋势",
  totalCost: "估算总费用",
  totalTokens: "总 Token",
  window24h: "24 小时",
  window7d: "7 天",
  window30d: "30 天",
  costByModel: "按模型费用汇总",
};

interface ProviderMeta {
  label: string;
  baseRequired: boolean;
  basePlaceholder: string;
  baseHintEn: string;
  baseHintZh: string;
  upstreamExample: string;
}

const PROVIDER_META: Record<ProviderKind, ProviderMeta> = {
  openai_compatible: {
    label: "OpenAI-compatible",
    baseRequired: true,
    basePlaceholder: "http://inference:8080/v1",
    baseHintEn:
      "Full base URL (usually ends with /v1). Must be in NEXUS_AI_ALLOWED_BASES.",
    baseHintZh:
      "填写完整基础地址（通常以 /v1 结尾），须在 NEXUS_AI_ALLOWED_BASES 中。",
    upstreamExample: "llama-3.1-8b-instruct",
  },
  lmstudio: {
    label: "LM Studio",
    baseRequired: true,
    basePlaceholder: "http://127.0.0.1:1234",
    baseHintEn:
      "Server root URL without /v1. Tip: you can also one-click sync models from the LM Studio tab.",
    baseHintZh:
      "填写不带 /v1 的服务根地址。提示：也可直接在 LM Studio 页面一键同步模型。",
    upstreamExample: "qwen/qwen3-8b",
  },
  ollama: {
    label: "Ollama",
    baseRequired: true,
    basePlaceholder: "http://127.0.0.1:11434",
    baseHintEn:
      "Ollama root URL without /v1. Tip: you can also one-click sync models from the Ollama tab.",
    baseHintZh:
      "填写不带 /v1 的 Ollama 根地址。提示：也可直接在 Ollama 页面一键同步模型。",
    upstreamExample: "qwen3:8b",
  },
  openai: {
    label: "OpenAI",
    baseRequired: false,
    basePlaceholder: "Leave blank for official OpenAI API",
    baseHintEn: en.cloudBaseHint,
    baseHintZh: zh.cloudBaseHint,
    upstreamExample: "gpt-4o-mini",
  },
  anthropic: {
    label: "Anthropic",
    baseRequired: false,
    basePlaceholder: "Leave blank for official Anthropic API",
    baseHintEn: en.cloudBaseHint,
    baseHintZh: zh.cloudBaseHint,
    upstreamExample: "claude-sonnet-4-20250514",
  },
  gemini: {
    label: "Gemini",
    baseRequired: false,
    basePlaceholder: "Leave blank for official Gemini API",
    baseHintEn: en.cloudBaseHint,
    baseHintZh: zh.cloudBaseHint,
    upstreamExample: "gemini-2.5-flash",
  },
  deepseek: {
    label: "DeepSeek",
    baseRequired: false,
    basePlaceholder: "Leave blank for official DeepSeek API",
    baseHintEn: en.cloudBaseHint,
    baseHintZh: zh.cloudBaseHint,
    upstreamExample: "deepseek-chat",
  },
  openrouter: {
    label: "OpenRouter",
    baseRequired: false,
    basePlaceholder: "Leave blank for official OpenRouter API",
    baseHintEn: en.cloudBaseHint,
    baseHintZh: zh.cloudBaseHint,
    upstreamExample: "openai/gpt-4o-mini",
  },
};

const kinds: ProviderKind[] = [
  "openai_compatible",
  "lmstudio",
  "ollama",
  "openai",
  "anthropic",
  "gemini",
  "deepseek",
  "openrouter",
];

function suggestAliasFromUpstream(upstream: string): string {
  const base = upstream.trim().split("/").pop() || upstream.trim();
  return base
    .replace(/[^A-Za-z0-9_.-]+/g, "-")
    .replace(/^[^A-Za-z0-9]+/, "")
    .slice(0, 100);
}

function CopyButton({
  value,
  label,
  copiedLabel,
}: {
  value: string;
  label: string;
  copiedLabel: string;
}) {
  const [copied, setCopied] = useState(false);
  return (
    <button
      type="button"
      className="small-button"
      onClick={() => {
        void navigator.clipboard?.writeText(value).then(() => {
          setCopied(true);
          window.setTimeout(() => setCopied(false), 1800);
        });
      }}
    >
      {copied ? copiedLabel : label}
    </button>
  );
}

export function useAi<T>(path: string) {
  return useQuery({
    queryKey: ["ai", path],
    queryFn: ({ signal }) => api<T>("/ai" + path, { signal }),
  });
}

function Providers({
  items,
  models,
  allowedBases,
}: {
  items: Provider[];
  models: Model[];
  allowedBases: string[];
}) {
  const lang = useLanguage();
  const text = lang === "zh-CN" ? zh : en;
  const isZh = lang === "zh-CN";
  const [editing, setEditing] = useState<Provider | null>(null);
  const [name, setName] = useState("");
  const [kind, setKind] = useState<ProviderKind>("openai_compatible");
  const [apiBase, setApiBase] = useState("");
  const [apiKey, setApiKey] = useState("");
  const client = useQueryClient();

  function resetForm() {
    setEditing(null);
    setName("");
    setKind("openai_compatible");
    setApiBase("");
    setApiKey("");
  }

  function startEdit(item: Provider) {
    setEditing(item);
    setName(item.name);
    setKind(item.kind);
    setApiBase(item.api_base ?? "");
    setApiKey("");
  }

  const action = useMutation({
    mutationFn: ({
      method,
      id,
      body,
    }: {
      method: "POST" | "PUT" | "DELETE";
      id?: string;
      body?: Schema["ProviderInput"];
    }) =>
      api<Provider | void>("/ai/providers" + (id ? "/" + id : ""), {
        method,
        body,
      }),
    onSuccess: (_res, vars) => {
      if (vars.method !== "DELETE") resetForm();
      void client.invalidateQueries({ queryKey: ["ai", "/providers"] });
    },
  });

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmedBase = apiBase.trim();
    const trimmedKey = apiKey.trim();
    const body: Schema["ProviderInput"] = {
      name: name.trim(),
      kind,
      api_base: trimmedBase || null,
      ...(trimmedKey ? { api_key: trimmedKey } : {}),
    };
    action.mutate({ method: editing ? "PUT" : "POST", id: editing?.id, body });
  }

  const meta = PROVIDER_META[kind];
  const normalizedBase = apiBase.trim().replace(/\/+$/, "");
  const baseNotAllowed =
    Boolean(normalizedBase) && !allowedBases.includes(normalizedBase);
  const editingHasRoutes = Boolean(
    editing && models.some((m) => m.provider_id === editing.id),
  );

  return (
    <section className="panel editor">
      <h2>{text.providers}</h2>
      {items.length === 0 ? (
        <p className="muted">{text.noProviders}</p>
      ) : (
        <ul className="ai-list">
          {items.map((item) => {
            const routeCount = models.filter(
              (m) => m.provider_id === item.id,
            ).length;
            return (
              <li key={item.id}>
                <div>
                  <strong>{item.name}</strong>
                  <small>
                    {PROVIDER_META[item.kind].label}
                    {item.api_base ? " · " + item.api_base : ""}
                    {routeCount > 0
                      ? ` · ${routeCount} ${isZh ? "条路由" : routeCount === 1 ? "route" : "routes"}`
                      : ""}
                  </small>
                </div>
                <div className="row-actions">
                  {item.has_api_key && <Badge>{text.saved}</Badge>}
                  <button
                    type="button"
                    className="small-button"
                    onClick={() => startEdit(item)}
                  >
                    {text.edit}
                  </button>
                  <button
                    type="button"
                    className="small-button"
                    onClick={() => {
                      if (window.confirm(text.confirmRemove))
                        action.mutate({ method: "DELETE", id: item.id });
                    }}
                  >
                    {text.remove}
                  </button>
                </div>
              </li>
            );
          })}
        </ul>
      )}
      <form className="ai-form" onSubmit={submit}>
        {editing && (
          <div className="callout" style={{ marginBottom: "0.75rem" }}>
            <strong>
              {text.editingProvider}: {editing.name}
            </strong>
            {editingHasRoutes && (
              <span className="muted">{text.providerBoundHint}</span>
            )}
          </div>
        )}
        <div className="fields">
          <label>
            {t("name")}
            <input
              name="name"
              required
              value={name}
              onChange={(event) => setName(event.target.value)}
              placeholder={
                isZh
                  ? "例如：本地 Ollama 或 OpenAI"
                  : "e.g. Local Ollama or OpenAI"
              }
              maxLength={100}
            />
          </label>
          <label>
            {text.kind}
            <select
              name="kind"
              aria-label={text.kind}
              value={kind}
              disabled={editingHasRoutes}
              onChange={(event) => {
                const next = event.target.value as ProviderKind;
                setKind(next);
                if (!PROVIDER_META[next].baseRequired && !editing) {
                  setApiBase("");
                }
              }}
            >
              {kinds.map((entry) => (
                <option key={entry} value={entry}>
                  {PROVIDER_META[entry].label}
                </option>
              ))}
            </select>
          </label>
          <label>
            {meta.baseRequired ? text.base : text.baseOptional}
            <input
              name="base"
              type="url"
              required={meta.baseRequired}
              disabled={editingHasRoutes}
              value={apiBase}
              onChange={(event) => setApiBase(event.target.value)}
              placeholder={meta.basePlaceholder}
            />
            <small className="muted">
              {isZh ? meta.baseHintZh : meta.baseHintEn}
            </small>
            {meta.baseRequired &&
              allowedBases.length > 0 &&
              !editingHasRoutes && (
                <div className="chip-row">
                  <small className="muted">{text.allowlistLabel}</small>
                  {allowedBases.map((base) => (
                    <button
                      key={base}
                      type="button"
                      className="chip-btn"
                      onClick={() => setApiBase(base)}
                    >
                      {base}
                    </button>
                  ))}
                </div>
              )}
            {meta.baseRequired && allowedBases.length === 0 && (
              <small style={{ color: "var(--warn)" }}>
                {text.allowlistEmpty}
              </small>
            )}
            {baseNotAllowed && allowedBases.length > 0 && (
              <small style={{ color: "var(--warn)" }}>
                {text.allowlistMismatch}
              </small>
            )}
          </label>
          <label>
            {meta.baseRequired ? text.keyOptional : text.key}
            <input
              name="key"
              type="password"
              autoComplete="new-password"
              value={apiKey}
              onChange={(event) => setApiKey(event.target.value)}
              placeholder={editing?.has_api_key ? text.keepKey : undefined}
              maxLength={4096}
            />
            <small className="muted">
              {editing?.has_api_key
                ? text.keepKey
                : meta.baseRequired
                  ? text.localKeyHint
                  : text.cloudKeyHint}
            </small>
          </label>
        </div>
        {action.isError && <ErrorBanner error={action.error} />}
        <div className="button-row">
          <button className="button primary" disabled={action.isPending}>
            {editing ? t("save") : text.newProvider}
          </button>
          {editing && (
            <button type="button" className="button" onClick={resetForm}>
              {t("cancel")}
            </button>
          )}
        </div>
      </form>
    </section>
  );
}

function parseOptionalNumber(raw: string): number | null {
  const value = raw.trim();
  if (!value) return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function parseOptionalInt(raw: string): number | null {
  const parsed = parseOptionalNumber(raw);
  return parsed === null ? null : Math.trunc(parsed);
}

function parseFallbacks(raw: string): string[] {
  return raw
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);
}

function formatUsd(value: number | null | undefined): string {
  if (value === null || value === undefined || value === 0) return "$0.00";
  if (value < 0.01) return "$" + value.toFixed(4);
  return "$" + value.toFixed(2);
}

function QuotaBar({
  label,
  used,
  limit,
  format,
}: {
  label: string;
  used: number;
  limit: number;
  format: (value: number) => string;
}) {
  const ratio = limit > 0 ? Math.min(1, used / limit) : 0;
  const cls = ratio >= 1 ? "danger" : ratio >= 0.8 ? "warn" : "";
  return (
    <div className="quota-item">
      <div className="quota-meta">
        <span>{label}</span>
        <span>
          {format(used)} / {format(limit)}
        </span>
      </div>
      <div className="quota-track">
        <div
          className={`quota-fill ${cls}`.trim()}
          style={{ width: `${Math.round(ratio * 100)}%` }}
        />
      </div>
    </div>
  );
}

function Models({
  items,
  providers,
  enabled,
}: {
  items: Model[];
  providers: Provider[];
  enabled: boolean;
}) {
  const text = useLanguage() === "zh-CN" ? zh : en;
  const [editing, setEditing] = useState<Model | null>(null);
  const [providerId, setProviderId] = useState("");
  const [upstream, setUpstream] = useState("");
  const [alias, setAlias] = useState("");
  const [aliasTouched, setAliasTouched] = useState(false);
  const [inputPrice, setInputPrice] = useState("");
  const [outputPrice, setOutputPrice] = useState("");
  const [fallbacks, setFallbacks] = useState("");
  const [result, setResult] = useState<{
    name: string;
    value: ModelTest;
  } | null>(null);
  const client = useQueryClient();

  const effectiveProviderId =
    providerId && providers.some((p) => p.id === providerId)
      ? providerId
      : (providers[0]?.id ?? "");
  const selectedProvider = providers.find((p) => p.id === effectiveProviderId);

  function resetForm() {
    setEditing(null);
    setUpstream("");
    setAlias("");
    setAliasTouched(false);
    setInputPrice("");
    setOutputPrice("");
    setFallbacks("");
  }

  function startEdit(item: Model) {
    setEditing(item);
    setInputPrice(
      item.input_price_per_1m != null ? String(item.input_price_per_1m) : "",
    );
    setOutputPrice(
      item.output_price_per_1m != null ? String(item.output_price_per_1m) : "",
    );
    setFallbacks((item.fallback_models ?? []).join(", "));
  }

  const action = useMutation({
    mutationFn: async ({
      kind,
      id,
      body,
      updateBody,
    }: {
      kind: "new" | "update" | "test" | "remove";
      id?: string;
      body?: Schema["ModelInput"];
      updateBody?: Schema["ModelUpdate"];
      name?: string;
    }) => {
      if (kind === "test")
        return api<ModelTest>("/ai/models/" + id + "/test", { method: "POST" });
      if (kind === "remove")
        return api<void>("/ai/models/" + id, { method: "DELETE" });
      if (kind === "update")
        return api<Model>("/ai/models/" + id, {
          method: "PUT",
          body: updateBody,
        });
      return api<Model>("/ai/models", { method: "POST", body });
    },
    onSuccess: (value, options) => {
      if (options.kind === "test" && value && "text" in value) {
        setResult({ name: options.name ?? "", value });
      } else {
        if (options.kind === "new" || options.kind === "update") resetForm();
        void client.invalidateQueries({ queryKey: ["ai", "/models"] });
      }
    },
  });

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const input_price_per_1m = parseOptionalNumber(inputPrice);
    const output_price_per_1m = parseOptionalNumber(outputPrice);
    const fallback_models = parseFallbacks(fallbacks);
    if (editing) {
      action.mutate({
        kind: "update",
        id: editing.id,
        updateBody: {
          input_price_per_1m,
          output_price_per_1m,
          fallback_models,
        },
      });
      return;
    }
    action.mutate({
      kind: "new",
      body: {
        name: alias.trim(),
        upstream_name: upstream.trim(),
        provider_id: effectiveProviderId,
        input_price_per_1m,
        output_price_per_1m,
        fallback_models,
      },
    });
  }

  const candidateFallbacks = items.filter(
    (item) => item.name !== (editing?.name ?? alias.trim()),
  );

  function addFallbackChip(nameToAdd: string) {
    const current = parseFallbacks(fallbacks);
    if (!current.includes(nameToAdd)) {
      setFallbacks([...current, nameToAdd].join(", "));
    }
  }

  return (
    <section className="panel editor">
      <h2>{text.models}</h2>
      {items.length === 0 ? (
        <p className="muted">{text.noModels}</p>
      ) : (
        <ul className="ai-list">
          {items.map((item) => (
            <li key={item.id}>
              <div>
                <strong>{item.name}</strong>
                <small>
                  {item.upstream_name} ·{" "}
                  {
                    providers.find((picked) => picked.id === item.provider_id)
                      ?.name
                  }
                  {(item.input_price_per_1m != null ||
                    item.output_price_per_1m != null) &&
                    ` · ${text.pricingTag}: $${item.input_price_per_1m ?? 0}/$${item.output_price_per_1m ?? 0} per 1M`}
                  {item.fallback_models && item.fallback_models.length > 0 && (
                    <>
                      {" "}
                      · {text.fallbackTag}: {item.fallback_models.join(" → ")}
                    </>
                  )}
                </small>
              </div>
              <div className="row-actions">
                <CopyButton
                  value={item.name}
                  label={text.copyAlias}
                  copiedLabel={text.copied}
                />
                <button
                  type="button"
                  className="small-button"
                  disabled={action.isPending}
                  onClick={() => startEdit(item)}
                >
                  {text.editPolicy}
                </button>
                <button
                  type="button"
                  className="small-button"
                  disabled={!enabled || action.isPending}
                  onClick={() => {
                    setResult(null);
                    action.mutate({
                      kind: "test",
                      id: item.id,
                      name: item.name,
                    });
                  }}
                >
                  {text.test}
                </button>
                <button
                  type="button"
                  className="small-button"
                  disabled={!enabled || action.isPending}
                  onClick={() => {
                    if (window.confirm(text.confirmRemove))
                      action.mutate({ kind: "remove", id: item.id });
                  }}
                >
                  {text.remove}
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}
      {result && (
        <div className="ai-result" role="status">
          <Badge tone="good">{text.ready}</Badge>{" "}
          <span>
            {result.name} · {result.value.duration_ms} ms
          </span>
          <p>{result.value.text}</p>
        </div>
      )}
      <form className="ai-form" onSubmit={submit}>
        {editing && (
          <div className="callout" style={{ marginBottom: "0.75rem" }}>
            <strong>
              {text.editingModel}: <code>{editing.name}</code>
            </strong>
          </div>
        )}
        {!editing && (
          <div className="fields">
            <label>
              {text.provider}
              <select
                name="provider"
                required
                aria-label={text.provider}
                value={effectiveProviderId}
                onChange={(event) => setProviderId(event.target.value)}
              >
                {providers.length === 0 && <option value="">—</option>}
                {providers.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.name} ({PROVIDER_META[item.kind].label})
                  </option>
                ))}
              </select>
            </label>
            <label>
              {text.upstream}
              <input
                name="model"
                required
                value={upstream}
                onChange={(event) => {
                  const next = event.target.value;
                  setUpstream(next);
                  if (!aliasTouched) {
                    setAlias(suggestAliasFromUpstream(next));
                  }
                }}
                placeholder={
                  selectedProvider
                    ? PROVIDER_META[selectedProvider.kind].upstreamExample
                    : "gpt-4o-mini"
                }
                maxLength={160}
              />
            </label>
            <label>
              {text.alias}
              <input
                name="alias"
                required
                value={alias}
                onChange={(event) => {
                  setAliasTouched(true);
                  setAlias(event.target.value);
                }}
                placeholder="fast-chat"
                maxLength={100}
              />
              <small className="muted">{text.aliasHint}</small>
            </label>
          </div>
        )}

        <details className="lms-preset-details" open={Boolean(editing)}>
          <summary>{text.advancedPolicy}</summary>
          <div className="fields">
            <label>
              {text.inputPrice}
              <input
                name="input_price"
                type="number"
                step="0.0001"
                min={0}
                max={10000}
                value={inputPrice}
                onChange={(event) => setInputPrice(event.target.value)}
                placeholder="0.50"
              />
            </label>
            <label>
              {text.outputPrice}
              <input
                name="output_price"
                type="number"
                step="0.0001"
                min={0}
                max={10000}
                value={outputPrice}
                onChange={(event) => setOutputPrice(event.target.value)}
                placeholder="1.50"
              />
            </label>
            <label style={{ gridColumn: "1 / -1" }}>
              {text.fallbacks}
              <input
                name="fallbacks"
                value={fallbacks}
                onChange={(event) => setFallbacks(event.target.value)}
                placeholder="backup-model-a, backup-model-b"
              />
              {candidateFallbacks.length > 0 && (
                <div className="chip-row">
                  <small className="muted">{text.fallbackChips}</small>
                  {candidateFallbacks.map((candidate) => (
                    <button
                      key={candidate.id}
                      type="button"
                      className="chip-btn"
                      onClick={() => addFallbackChip(candidate.name)}
                    >
                      + {candidate.name}
                    </button>
                  ))}
                </div>
              )}
            </label>
          </div>
        </details>

        {!editing && !enabled && (
          <p className="muted panel-subtitle">{text.needGatewayForModels}</p>
        )}
        {!editing && enabled && providers.length === 0 && (
          <p className="muted panel-subtitle">{text.needProviderForModels}</p>
        )}
        {action.isError && <ErrorBanner error={action.error} />}
        <div className="button-row">
          <button
            className="button primary"
            disabled={
              editing
                ? action.isPending
                : !enabled || !providers.length || action.isPending
            }
          >
            {editing ? `${t("save")} (${editing.name})` : text.newModel}
          </button>
          {editing && (
            <button type="button" className="button" onClick={resetForm}>
              {t("cancel")}
            </button>
          )}
        </div>
      </form>
    </section>
  );
}

function Credentials({ items }: { items: Credential[] }) {
  const text = useLanguage() === "zh-CN" ? zh : en;
  const [issued, setIssued] = useState("");
  const [editing, setEditing] = useState<Credential | null>(null);
  const [name, setName] = useState("");
  const [dailyTokens, setDailyTokens] = useState("");
  const [monthlyTokens, setMonthlyTokens] = useState("");
  const [dailyBudget, setDailyBudget] = useState("");
  const [monthlyBudget, setMonthlyBudget] = useState("");
  const client = useQueryClient();

  function resetForm() {
    setEditing(null);
    setName("");
    setDailyTokens("");
    setMonthlyTokens("");
    setDailyBudget("");
    setMonthlyBudget("");
  }

  function startEdit(item: Credential) {
    setEditing(item);
    setName(item.name);
    setDailyTokens(
      item.daily_token_limit != null ? String(item.daily_token_limit) : "",
    );
    setMonthlyTokens(
      item.monthly_token_limit != null ? String(item.monthly_token_limit) : "",
    );
    setDailyBudget(
      item.daily_budget_usd != null ? String(item.daily_budget_usd) : "",
    );
    setMonthlyBudget(
      item.monthly_budget_usd != null ? String(item.monthly_budget_usd) : "",
    );
  }

  const action = useMutation({
    mutationFn: async ({
      kind,
      id,
      createBody,
      updateBody,
    }: {
      kind: "create" | "update" | "revoke";
      id?: string;
      createBody?: Schema["NewKey"];
      updateBody?: Schema["KeyUpdate"];
    }) => {
      if (kind === "revoke")
        return api<void>("/ai/keys/" + id, { method: "DELETE" });
      if (kind === "update")
        return api<Credential>("/ai/keys/" + id, {
          method: "PUT",
          body: updateBody,
        });
      return api<Issued>("/ai/keys", { method: "POST", body: createBody });
    },
    gcTime: 0,
    onSuccess: (res, vars) => {
      if (
        vars.kind === "create" &&
        res &&
        "key" in res &&
        typeof res.key === "string"
      )
        setIssued(res.key);
      if (vars.kind !== "revoke") resetForm();
      void client.invalidateQueries({ queryKey: ["ai", "/keys"] });
    },
  });

  return (
    <section className="panel editor">
      <h2>{text.keys}</h2>
      {items.length === 0 ? (
        <p className="muted">{text.noKeys}</p>
      ) : (
        <ul className="ai-list">
          {items.map((item) => (
            <li key={item.id}>
              <div style={{ flex: 1 }}>
                <strong>{item.name}</strong>
                {(item.daily_token_limit != null ||
                  item.monthly_token_limit != null ||
                  item.daily_budget_usd != null ||
                  item.monthly_budget_usd != null) && (
                  <div className="quota-bars">
                    {item.daily_token_limit != null && (
                      <QuotaBar
                        label={text.dailyTokens}
                        used={item.daily_tokens_used ?? 0}
                        limit={item.daily_token_limit}
                        format={(v) => v.toLocaleString()}
                      />
                    )}
                    {item.monthly_token_limit != null && (
                      <QuotaBar
                        label={text.monthlyTokens}
                        used={item.monthly_tokens_used ?? 0}
                        limit={item.monthly_token_limit}
                        format={(v) => v.toLocaleString()}
                      />
                    )}
                    {item.daily_budget_usd != null && (
                      <QuotaBar
                        label={text.dailySpend}
                        used={item.daily_cost_usd ?? 0}
                        limit={item.daily_budget_usd}
                        format={(v) => formatUsd(v)}
                      />
                    )}
                    {item.monthly_budget_usd != null && (
                      <QuotaBar
                        label={text.monthlySpend}
                        used={item.monthly_cost_usd ?? 0}
                        limit={item.monthly_budget_usd}
                        format={(v) => formatUsd(v)}
                      />
                    )}
                  </div>
                )}
              </div>
              <div className="row-actions">
                <Badge tone={item.revoked_at === null ? "good" : "muted"}>
                  {item.revoked_at === null ? text.valid : text.revoked}
                </Badge>
                {item.revoked_at === null && (
                  <>
                    <button
                      type="button"
                      className="small-button"
                      disabled={action.isPending}
                      onClick={() => startEdit(item)}
                    >
                      {text.editQuota}
                    </button>
                    <button
                      type="button"
                      className="small-button"
                      disabled={action.isPending}
                      onClick={() =>
                        action.mutate({ kind: "revoke", id: item.id })
                      }
                    >
                      {text.revoke}
                    </button>
                  </>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
      {issued && (
        <div className="ai-result" role="status">
          <label>
            {text.once}
            <input
              readOnly
              value={issued}
              onFocus={(event) => event.currentTarget.select()}
            />
          </label>
          <div className="actions-row" style={{ marginTop: "0.5rem" }}>
            <CopyButton
              value={issued}
              label={text.copy}
              copiedLabel={text.copied}
            />
            <button
              type="button"
              className="button compact"
              onClick={() => {
                setIssued("");
                action.reset();
              }}
            >
              {text.dismiss}
            </button>
          </div>
        </div>
      )}
      <form
        className="ai-form"
        onSubmit={(event) => {
          event.preventDefault();
          const payload = {
            name: name.trim(),
            daily_token_limit: parseOptionalInt(dailyTokens),
            monthly_token_limit: parseOptionalInt(monthlyTokens),
            daily_budget_usd: parseOptionalNumber(dailyBudget),
            monthly_budget_usd: parseOptionalNumber(monthlyBudget),
          };
          if (editing) {
            action.mutate({
              kind: "update",
              id: editing.id,
              updateBody: payload,
            });
          } else {
            action.mutate({ kind: "create", createBody: payload });
          }
        }}
      >
        {editing && (
          <div className="callout" style={{ marginBottom: "0.75rem" }}>
            <strong>
              {text.editingKey}: {editing.name}
            </strong>
          </div>
        )}
        <div className="fields">
          <label>
            {t("name")}
            <input
              name="name"
              placeholder="Open WebUI"
              required
              maxLength={100}
              value={name}
              onChange={(event) => setName(event.target.value)}
            />
          </label>
          <label>
            {text.dailyTokenLimit}
            <input
              name="daily_token_limit"
              type="number"
              min={1}
              value={dailyTokens}
              onChange={(event) => setDailyTokens(event.target.value)}
              placeholder="500000"
            />
          </label>
          <label>
            {text.monthlyTokenLimit}
            <input
              name="monthly_token_limit"
              type="number"
              min={1}
              value={monthlyTokens}
              onChange={(event) => setMonthlyTokens(event.target.value)}
              placeholder="10000000"
            />
          </label>
          <label>
            {text.dailyBudget}
            <input
              name="daily_budget_usd"
              type="number"
              step="0.01"
              min={0.01}
              value={dailyBudget}
              onChange={(event) => setDailyBudget(event.target.value)}
              placeholder="5.00"
            />
          </label>
          <label>
            {text.monthlyBudget}
            <input
              name="monthly_budget_usd"
              type="number"
              step="0.01"
              min={0.01}
              value={monthlyBudget}
              onChange={(event) => setMonthlyBudget(event.target.value)}
              placeholder="50.00"
            />
          </label>
        </div>
        {action.isError && <ErrorBanner error={action.error} />}
        <div className="button-row">
          <button className="button primary" disabled={action.isPending}>
            {editing ? t("save") : text.create}
          </button>
          {editing && (
            <button type="button" className="button" onClick={resetForm}>
              {t("cancel")}
            </button>
          )}
        </div>
      </form>
    </section>
  );
}

function UsageTrendsPanel() {
  const text = useLanguage() === "zh-CN" ? zh : en;
  const [windowKey, setWindowKey] = useState<"24h" | "7d" | "30d">("7d");
  const trends = useQuery({
    queryKey: ["ai", "/usage/trends", windowKey],
    queryFn: ({ signal }) =>
      api<UsageTrends>(`/ai/usage/trends?window=${windowKey}`, { signal }),
    refetchInterval: 10000,
  });

  const buckets = trends.data?.buckets ?? [];
  const maxVal = Math.max(
    1,
    ...buckets.map((b) =>
      trends.data && trends.data.total_cost_usd > 0
        ? b.estimated_cost_usd
        : b.input_tokens + b.output_tokens || b.requests,
    ),
  );
  const useCost = (trends.data?.total_cost_usd ?? 0) > 0;

  return (
    <section className="panel editor">
      <div className="panel-head">
        <h2>{text.trends}</h2>
        <div className="actions-row">
          {(["24h", "7d", "30d"] as const).map((w) => (
            <button
              key={w}
              type="button"
              className={
                windowKey === w ? "button compact primary" : "button compact"
              }
              onClick={() => setWindowKey(w)}
            >
              {w === "24h"
                ? text.window24h
                : w === "7d"
                  ? text.window7d
                  : text.window30d}
            </button>
          ))}
        </div>
      </div>

      {trends.data && (
        <>
          <div className="metrics">
            <article className="metric-card">
              <span>{text.totalCost}</span>
              <strong>{formatUsd(trends.data.total_cost_usd)}</strong>
            </article>
            <article className="metric-card">
              <span>{text.totalTokens}</span>
              <strong>
                {(
                  trends.data.total_input_tokens +
                  trends.data.total_output_tokens
                ).toLocaleString()}
              </strong>
            </article>
            <article className="metric-card">
              <span>{text.count}</span>
              <strong>{trends.data.total_requests}</strong>
            </article>
            <article className="metric-card">
              <span>{text.fallbackHits}</span>
              <strong>{trends.data.total_fallbacks}</strong>
            </article>
          </div>

          {buckets.length > 0 && (
            <svg
              className="trend-svg"
              viewBox={`0 0 ${Math.max(300, buckets.length * 24)} 140`}
              role="img"
              aria-label={text.trends}
            >
              {buckets.map((bucket, idx) => {
                const metric = useCost
                  ? bucket.estimated_cost_usd
                  : bucket.input_tokens + bucket.output_tokens ||
                    bucket.requests;
                const barH = Math.max(
                  metric > 0 ? 4 : 1,
                  Math.round((metric / maxVal) * 100),
                );
                const x = idx * 24 + 4;
                const y = 112 - barH;
                return (
                  <g key={bucket.bucket_start}>
                    <rect
                      x={x}
                      y={y}
                      width={16}
                      height={barH}
                      rx={3}
                      fill="var(--accent)"
                      opacity={metric > 0 ? 0.9 : 0.2}
                    >
                      <title>
                        {`${bucket.label}: ${bucket.requests} req, ${(bucket.input_tokens + bucket.output_tokens).toLocaleString()} tok, ${formatUsd(bucket.estimated_cost_usd)}`}
                      </title>
                    </rect>
                    {(buckets.length <= 12 || idx % 4 === 0) && (
                      <text
                        x={x + 8}
                        y={130}
                        textAnchor="middle"
                        fontSize="9"
                        fill="var(--muted)"
                      >
                        {bucket.label}
                      </text>
                    )}
                  </g>
                );
              })}
            </svg>
          )}

          {trends.data.by_model.length > 0 && (
            <div style={{ marginTop: "0.9rem" }}>
              <h3 style={{ marginBottom: "0.45rem" }}>{text.costByModel}</h3>
              <div className="table-scroll">
                <table>
                  <thead>
                    <tr>
                      <th scope="col">{text.alias}</th>
                      <th scope="col">{text.count}</th>
                      <th scope="col">{text.fallbackHits}</th>
                      <th scope="col">{text.totalTokens}</th>
                      <th scope="col">{text.estimatedCost}</th>
                    </tr>
                  </thead>
                  <tbody>
                    {trends.data.by_model.map((row) => (
                      <tr key={row.model}>
                        <td>
                          <code>{row.model}</code>
                        </td>
                        <td>{row.requests}</td>
                        <td>{row.fallbacks}</td>
                        <td>{row.tokens.toLocaleString()}</td>
                        <td>{formatUsd(row.estimated_cost_usd)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </>
      )}
    </section>
  );
}

function UsageTable({ rows }: { rows: Usage[] }) {
  const text = useLanguage() === "zh-CN" ? zh : en;
  const ms = (value: number | null) =>
    value === null ? "—" : Math.round(value) + " ms";
  return (
    <section className="panel">
      <div className="panel-header">
        <h2>{text.usage}</h2>
      </div>
      {rows.length === 0 ? (
        <p className="empty">{text.noUsage}</p>
      ) : (
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th scope="col">{t("name")}</th>
                <th scope="col">{text.alias}</th>
                {(
                  [
                    "count",
                    "errors",
                    "fallbackHits",
                    "input",
                    "output",
                    "estimatedCost",
                    "latency",
                    "ttft",
                  ] as const
                ).map((label) => (
                  <th key={label} scope="col">
                    {text[label]}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.key_id + row.model}>
                  <th scope="row">{row.client}</th>
                  <td>{row.model}</td>
                  <td>{row.requests}</td>
                  <td>{row.failures}</td>
                  <td>{row.fallback_count ?? 0}</td>
                  <td>{row.input_tokens ?? "—"}</td>
                  <td>{row.output_tokens ?? "—"}</td>
                  <td>{formatUsd(row.estimated_cost_usd)}</td>
                  <td>{ms(row.mean_duration_ms)}</td>
                  <td>{ms(row.mean_first_token_ms)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

export function AiGateway() {
  const text = useLanguage() === "zh-CN" ? zh : en;
  const gateway = useAi<GatewayStatus>("/gateway");
  const providers = useAi<Provider[]>("/providers");
  const models = useAi<Model[]>("/models");
  const keys = useAi<Credential[]>("/keys");
  const usage = useQuery({
    queryKey: ["ai", "/usage"],
    queryFn: ({ signal }) => api<Usage[]>("/ai/usage", { signal }),
    refetchInterval: 5000,
  });
  const problems = [gateway, providers, models, keys, usage].find(
    (query) => query.isError,
  );

  const publicEndpoint =
    window.location.origin + (gateway.data?.path ?? "/llm/v1");
  const composeEndpoint = "http://api:8000/llm/v1";
  const providerList = providers.data ?? [];
  const modelList = models.data ?? [];
  const keyList = keys.data ?? [];
  const activeKeyCount = keyList.filter(
    (item) => item.revoked_at === null,
  ).length;
  const sampleModel = modelList[0]?.name ?? "my-model";
  const curlSnippet = `curl ${publicEndpoint}/chat/completions \\\n  -H "Authorization: Bearer nxs_YOUR_KEY" \\\n  -H "Content-Type: application/json" \\\n  -d '{"model":"${sampleModel}","messages":[{"role":"user","content":"Hello"}]}'`;

  return (
    <>
      {problems && <ErrorBanner error={problems.error} />}
      {gateway.data && (
        <section className="panel editor ai-endpoint">
          <div className="section-header">
            <h2>{text.endpoint}</h2>
            <Badge tone={gateway.data.enabled ? "good" : "warn"}>
              {gateway.data.enabled ? text.enabled : text.disabled}
            </Badge>
          </div>
          <div className="copy-code-row">
            <code>{publicEndpoint}</code>
            <CopyButton
              value={publicEndpoint}
              label={text.copy}
              copiedLabel={text.copied}
            />
          </div>
          <div className="copy-code-row">
            <span className="muted" style={{ fontSize: "0.84rem" }}>
              {text.dockerEndpoint}:
            </span>
            <code>{composeEndpoint}</code>
            <CopyButton
              value={composeEndpoint}
              label={text.copy}
              copiedLabel={text.copied}
            />
          </div>

          <div className="setup-steps" aria-label="Model gateway setup steps">
            <div
              className="setup-step"
              data-done={String(gateway.data.enabled)}
            >
              <span className="setup-step-num">1</span>
              <div>
                <strong>{text.stepGateway}</strong>
                <small>
                  {gateway.data.enabled
                    ? text.stepGatewayReady
                    : text.stepGatewayPending}
                </small>
              </div>
            </div>
            <div
              className="setup-step"
              data-done={String(providerList.length > 0)}
            >
              <span className="setup-step-num">2</span>
              <div>
                <strong>{text.stepProviders}</strong>
                <small>
                  {providerList.length > 0
                    ? text.configuredCount(providerList.length)
                    : text.noneYet}
                </small>
              </div>
            </div>
            <div
              className="setup-step"
              data-done={String(modelList.length > 0)}
            >
              <span className="setup-step-num">3</span>
              <div>
                <strong>{text.stepModels}</strong>
                <small>
                  {modelList.length > 0
                    ? text.configuredCount(modelList.length)
                    : text.noneYet}
                </small>
              </div>
            </div>
            <div className="setup-step" data-done={String(activeKeyCount > 0)}>
              <span className="setup-step-num">4</span>
              <div>
                <strong>{text.stepKeys}</strong>
                <small>
                  {activeKeyCount > 0
                    ? text.activeCount(activeKeyCount)
                    : text.noneYet}
                </small>
              </div>
            </div>
          </div>

          {!gateway.data.enabled && (
            <div
              className="callout"
              data-tone="warn"
              style={{ marginTop: "0.85rem" }}
            >
              <strong>{text.disabledTitle}</strong>
              <span className="muted">{text.disabledHint}</span>
            </div>
          )}
        </section>
      )}
      <div className="ai-grid">
        {providers.data && (
          <Providers
            items={providers.data}
            models={modelList}
            allowedBases={gateway.data?.allowed_bases ?? []}
          />
        )}
        {models.data && (
          <Models
            items={models.data}
            providers={providerList}
            enabled={Boolean(gateway.data?.enabled)}
          />
        )}
        {keys.data && <Credentials items={keys.data} />}
        <section className="panel editor">
          <h2>{text.clients}</h2>
          <p className="muted">{text.existing}</p>
          <ul className="ai-list client-instructions">
            <li>
              <div>
                <strong>Open WebUI</strong>
                <small>{text.openwebui}</small>
              </div>
            </li>
            <li>
              <div>
                <strong>SillyTavern</strong>
                <small>{text.sillytavern}</small>
              </div>
            </li>
            <li>
              <div>
                <strong>code-server</strong>
                <small>{text.codeserver}</small>
              </div>
            </li>
          </ul>
          <details className="lms-preset-details">
            <summary>{text.quickTest}</summary>
            <pre>{curlSnippet}</pre>
            <div className="actions-row" style={{ marginTop: "0.5rem" }}>
              <CopyButton
                value={curlSnippet}
                label={text.copy}
                copiedLabel={text.copied}
              />
            </div>
          </details>
        </section>
      </div>
      <UsageTrendsPanel />
      {usage.data && <UsageTable rows={usage.data} />}
    </>
  );
}
