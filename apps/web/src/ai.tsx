import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import type { FormEvent } from "react";
import type { components } from "@nexus/contracts";
import { api } from "./api";
import { Badge, ErrorBanner } from "./common";
import { language, t } from "./copy";

type Schema = components["schemas"];
type Provider = Schema["ProviderView"];
type Model = Schema["ModelView"];
type Credential = Schema["KeyView"];
type Issued = Schema["IssuedKey"];
type ModelTest = Schema["TestResult"];
type Usage = Schema["UsageGroup"];

const en = {
  endpoint: "OpenAI-compatible endpoint",
  dockerEndpoint: "Clients on the Compose network",
  enabled: "Gateway enabled",
  disabled: "Gateway disabled",
  providers: "Providers",
  kind: "Provider type",
  base: "API base URL",
  key: "Provider API key",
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
  clients: "Client setup",
  usage: "Token usage",
  input: "Input tokens",
  output: "Output tokens",
  count: "Requests",
  errors: "Failures",
  latency: "Mean latency",
  ttft: "First token",
  newProvider: "Add provider",
  newModel: "Register model",
  edit: "Edit",
  remove: "Remove",
  ready: "Connection succeeded",
  keepKey: "Leave blank to keep the current key",
  noUsage: "No model requests recorded.",
  noModels: "No model routes registered.",
  noProviders: "No providers registered.",
  noKeys: "No application keys created.",
  existing: "Configure each client with a separate key.",
  openwebui: "Admin Settings → Connections → OpenAI API",
  sillytavern: "API Connections → Chat Completion → Custom (OpenAI-compatible)",
  codeserver:
    "Use the endpoint and key in an OpenAI-compatible extension or OPENAI_BASE_URL / OPENAI_API_KEY.",
  confirmRemove: "Remove this configuration?",
};
const zh: Record<keyof typeof en, string> = {
  endpoint: "OpenAI 兼容地址",
  dockerEndpoint: "同一 Compose 网络中的客户端",
  enabled: "网关已启用",
  disabled: "网关未启用",
  providers: "服务商",
  kind: "服务商类型",
  base: "API 基础地址",
  key: "服务商 API 密钥",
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
  clients: "客户端配置",
  usage: "Token 用量",
  input: "输入 Token",
  output: "输出 Token",
  count: "请求数",
  errors: "失败数",
  latency: "平均延迟",
  ttft: "首 Token 延迟",
  newProvider: "添加服务商",
  newModel: "注册模型",
  edit: "编辑",
  remove: "移除",
  ready: "连接成功",
  keepKey: "留空保留当前密钥",
  noUsage: "暂无模型请求记录。",
  noModels: "暂无模型路由。",
  noProviders: "暂无服务商。",
  noKeys: "暂无应用密钥。",
  existing: "为每个客户端分别使用一把密钥。",
  openwebui: "管理员设置 → 连接 → OpenAI API",
  sillytavern: "API 连接 → Chat Completion → Custom (OpenAI-compatible)",
  codeserver:
    "在兼容 OpenAI 的扩展里填入地址和密钥，或使用 OPENAI_BASE_URL 和 OPENAI_API_KEY。",
  confirmRemove: "移除此项配置？",
};
const a = (key: keyof typeof en) => (language === "zh-CN" ? zh : en)[key];
const kinds: Schema["ProviderInput"]["kind"][] = [
  "openai_compatible",
  "lmstudio",
  "openai",
  "anthropic",
  "gemini",
  "deepseek",
  "openrouter",
  "ollama",
];
const kindLabel = (value: Schema["ProviderInput"]["kind"]) =>
  ({
    openai_compatible: "OpenAI-compatible",
    lmstudio: "LM Studio",
    openai: "OpenAI",
    anthropic: "Anthropic",
    gemini: "Gemini",
    deepseek: "DeepSeek",
    openrouter: "OpenRouter",
    ollama: "Ollama",
  })[value];

export function useAi<T>(path: string) {
  return useQuery({
    queryKey: ["ai", path],
    queryFn: ({ signal }) => api<T>("/ai" + path, { signal }),
  });
}

function Providers({ items }: { items: Provider[] }) {
  const [editing, setEditing] = useState<Provider | null>(null);
  const client = useQueryClient();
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
    onSuccess: () => {
      setEditing(null);
      void client.invalidateQueries({ queryKey: ["ai", "/providers"] });
    },
  });
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    const key = String(fields.get("key"));
    const body = {
      name: String(fields.get("name")),
      kind: fields.get("kind") as Schema["ProviderInput"]["kind"],
      api_base: String(fields.get("base")) || null,
      ...(key && { api_key: key }),
    };
    form.reset();
    action.mutate({ method: editing ? "PUT" : "POST", id: editing?.id, body });
  }
  return (
    <section className="panel editor">
      <h2>{a("providers")}</h2>
      {items.length === 0 ? (
        <p className="muted">{a("noProviders")}</p>
      ) : (
        <ul className="ai-list">
          {items.map((item) => (
            <li key={item.id}>
              <div>
                <strong>{item.name}</strong>
                <small>
                  {kindLabel(item.kind)} {item.api_base && "· " + item.api_base}
                </small>
              </div>
              <div className="row-actions">
                {item.has_api_key && <Badge>{a("saved")}</Badge>}
                <button
                  type="button"
                  className="small-button"
                  onClick={() => setEditing(item)}
                >
                  {a("edit")}
                </button>
                <button
                  type="button"
                  className="small-button"
                  onClick={() => {
                    if (window.confirm(a("confirmRemove")))
                      action.mutate({ method: "DELETE", id: item.id });
                  }}
                >
                  {a("remove")}
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}
      <form key={editing?.id ?? "new"} className="ai-form" onSubmit={submit}>
        <div className="fields">
          <label>
            {t("name")}
            <input
              name="name"
              required
              defaultValue={editing?.name}
              maxLength={100}
            />
          </label>
          <label>
            {a("kind")}
            <select
              name="kind"
              aria-label={a("kind")}
              defaultValue={editing?.kind ?? "openai_compatible"}
            >
              {kinds.map((kind) => (
                <option key={kind} value={kind}>
                  {kindLabel(kind)}
                </option>
              ))}
            </select>
          </label>
          <label>
            {a("base")}
            <input
              name="base"
              type="url"
              defaultValue={editing?.api_base ?? ""}
              placeholder="http://inference:8080/v1"
            />
          </label>
          <label>
            {a("key")}
            <input
              name="key"
              type="password"
              autoComplete="new-password"
              maxLength={4096}
            />
            {editing?.has_api_key && (
              <small className="muted">{a("keepKey")}</small>
            )}
          </label>
        </div>
        {action.isError && <ErrorBanner error={action.error} />}
        <div className="button-row">
          <button className="button primary" disabled={action.isPending}>
            {editing ? t("save") : a("newProvider")}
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

function Models({
  items,
  providers,
  enabled,
}: {
  items: Model[];
  providers: Provider[];
  enabled: boolean;
}) {
  const [result, setResult] = useState<{
    name: string;
    value: ModelTest;
  } | null>(null);
  const client = useQueryClient();
  const action = useMutation({
    mutationFn: async ({
      kind,
      id,
      body,
    }: {
      kind: "new" | "test" | "remove";
      id?: string;
      body?: Schema["ModelInput"];
      name?: string;
    }) => {
      if (kind === "test")
        return api<ModelTest>("/ai/models/" + id + "/test", { method: "POST" });
      if (kind === "remove")
        return api<void>("/ai/models/" + id, { method: "DELETE" });
      return api<Model>("/ai/models", { method: "POST", body });
    },
    onSuccess: (value, options) => {
      if (options.kind === "test" && value && "text" in value)
        setResult({ name: options.name ?? "", value });
      else void client.invalidateQueries({ queryKey: ["ai", "/models"] });
    },
  });
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    action.mutate({
      kind: "new",
      body: {
        name: String(form.get("alias")),
        upstream_name: String(form.get("model")),
        provider_id: String(form.get("provider")),
      },
    });
  }
  return (
    <section className="panel editor">
      <h2>{a("models")}</h2>
      {items.length === 0 ? (
        <p className="muted">{a("noModels")}</p>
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
                </small>
              </div>
              <div className="row-actions">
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
                  {a("test")}
                </button>
                <button
                  type="button"
                  className="small-button"
                  disabled={!enabled || action.isPending}
                  onClick={() => {
                    if (window.confirm(a("confirmRemove")))
                      action.mutate({ kind: "remove", id: item.id });
                  }}
                >
                  {a("remove")}
                </button>
              </div>
            </li>
          ))}
        </ul>
      )}
      {result && (
        <div className="ai-result" role="status">
          <Badge tone="good">{a("ready")}</Badge>{" "}
          <span>
            {result.name} · {result.value.duration_ms} ms
          </span>
          <p>{result.value.text}</p>
        </div>
      )}
      <form className="ai-form" onSubmit={submit}>
        <div className="fields">
          <label>
            {a("alias")}
            <input name="alias" required maxLength={100} />
          </label>
          <label>
            {a("upstream")}
            <input name="model" required maxLength={160} />
          </label>
          <label>
            {a("provider")}
            <select name="provider" required aria-label={a("provider")}>
              <option value="">—</option>
              {providers.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name}
                </option>
              ))}
            </select>
          </label>
        </div>
        {action.isError && <ErrorBanner error={action.error} />}
        <div className="button-row">
          <button
            className="button primary"
            disabled={!enabled || !providers.length || action.isPending}
          >
            {a("newModel")}
          </button>
        </div>
      </form>
    </section>
  );
}

function Credentials({ items }: { items: Credential[] }) {
  const [issued, setIssued] = useState("");
  const client = useQueryClient();
  const action = useMutation({
    mutationFn: async ({ name, id }: { name?: string; id?: string }) =>
      id
        ? api<void>("/ai/keys/" + id, { method: "DELETE" })
        : api<Issued>("/ai/keys", { method: "POST", body: { name } }),
    gcTime: 0,
    onSuccess: (newKey) => {
      if (newKey) setIssued(newKey.key);
      void client.invalidateQueries({ queryKey: ["ai", "/keys"] });
    },
  });
  return (
    <section className="panel editor">
      <h2>{a("keys")}</h2>
      {items.length === 0 ? (
        <p className="muted">{a("noKeys")}</p>
      ) : (
        <ul className="ai-list">
          {items.map((item) => (
            <li key={item.id}>
              <strong>{item.name}</strong>
              <div className="row-actions">
                <Badge tone={item.revoked_at === null ? "good" : "muted"}>
                  {a(item.revoked_at === null ? "valid" : "revoked")}
                </Badge>
                {item.revoked_at === null && (
                  <button
                    type="button"
                    className="small-button"
                    disabled={action.isPending}
                    onClick={() => action.mutate({ id: item.id })}
                  >
                    {a("revoke")}
                  </button>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
      {issued && (
        <div className="ai-result">
          <label>
            {a("once")}
            <input
              readOnly
              value={issued}
              onFocus={(event) => event.currentTarget.select()}
            />
          </label>
          <button
            type="button"
            className="button compact"
            onClick={() => {
              setIssued("");
              action.reset();
            }}
          >
            {a("dismiss")}
          </button>
        </div>
      )}
      <form
        className="ai-form"
        onSubmit={(event) => {
          event.preventDefault();
          const form = event.currentTarget;
          action.mutate({ name: String(new FormData(form).get("name")) });
          form.reset();
        }}
      >
        <label>
          {t("name")}
          <input
            name="name"
            placeholder="Open WebUI"
            required
            maxLength={100}
          />
        </label>
        {action.isError && <ErrorBanner error={action.error} />}
        <div className="button-row">
          <button className="button primary" disabled={action.isPending}>
            {a("create")}
          </button>
        </div>
      </form>
    </section>
  );
}

function UsageTable({ rows }: { rows: Usage[] }) {
  const ms = (value: number | null) =>
    value === null ? "—" : Math.round(value) + " ms";
  return (
    <section className="panel">
      <div className="panel-header">
        <h2>{a("usage")}</h2>
      </div>
      {rows.length === 0 ? (
        <p className="empty">{a("noUsage")}</p>
      ) : (
        <div className="table-scroll">
          <table>
            <thead>
              <tr>
                <th scope="col">{t("name")}</th>
                <th scope="col">{a("alias")}</th>
                {(
                  [
                    "count",
                    "errors",
                    "input",
                    "output",
                    "latency",
                    "ttft",
                  ] as const
                ).map((label) => (
                  <th key={label} scope="col">
                    {a(label)}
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
                  <td>{row.input_tokens ?? "—"}</td>
                  <td>{row.output_tokens ?? "—"}</td>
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
  const gateway = useAi<Schema["GatewayStatus"]>("/gateway");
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
  return (
    <>
      {problems && <ErrorBanner error={problems.error} />}
      {gateway.data && (
        <section className="panel editor ai-endpoint">
          <div className="section-header">
            <h2>{a("endpoint")}</h2>
            <Badge tone={gateway.data.enabled ? "good" : "muted"}>
              {a(gateway.data.enabled ? "enabled" : "disabled")}
            </Badge>
          </div>
          <code>
            {window.location.origin + (gateway.data.path ?? "/llm/v1")}
          </code>
          <p className="muted">
            {a("dockerEndpoint")} <code>http://api:8000/llm/v1</code>
          </p>
        </section>
      )}
      <div className="ai-grid">
        {providers.data && <Providers items={providers.data} />}
        {models.data && (
          <Models
            items={models.data}
            providers={providers.data ?? []}
            enabled={Boolean(gateway.data?.enabled)}
          />
        )}
        {keys.data && <Credentials items={keys.data} />}
        <section className="panel editor">
          <h2>{a("clients")}</h2>
          <p className="muted">{a("existing")}</p>
          <ul className="ai-list client-instructions">
            <li>
              <div>
                <strong>Open WebUI</strong>
                <small>{a("openwebui")}</small>
              </div>
            </li>
            <li>
              <div>
                <strong>SillyTavern</strong>
                <small>{a("sillytavern")}</small>
              </div>
            </li>
            <li>
              <div>
                <strong>code-server</strong>
                <small>{a("codeserver")}</small>
              </div>
            </li>
          </ul>
        </section>
      </div>
      {usage.data && <UsageTable rows={usage.data} />}
    </>
  );
}
