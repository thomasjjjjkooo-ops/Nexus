import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import type { components } from "@nexus/contracts";
import { api } from "./api";
import { Badge, ErrorBanner, Timestamp } from "./common";
import { language, t } from "./copy";

type Schema = components["schemas"];
type Registry = Schema["McpServerRegistryView"];
type Server = Schema["McpServerView"];
type Client = Schema["McpClientView"];
type IssuedClient = Schema["IssuedMcpClient"];

const en = {
  hint: "Register allowlisted MCP servers (Streamable HTTP or SSE), probe live capabilities and tool catalogs, and issue per-application Bearer tokens scoped to specific servers via /mcp/v1/{server_id}.",
  allowlist: "Allowed MCP targets (NEXUS_MCP_TARGETS)",
  allowlistEmpty:
    "No MCP allowlist configured. Set NEXUS_MCP_TARGETS in the server environment.",
  servers: "MCP servers",
  addServer: "Register MCP server",
  editServer: "Edit MCP server",
  serverName: "Server name",
  transport: "Transport",
  streamableHttp: "Streamable HTTP",
  sse: "SSE",
  url: "Endpoint URL",
  authHeader: "Auth header name (optional)",
  authSecret: "Auth header value / token (optional)",
  keepSecret: "Leave blank to keep the secret for the same server URL.",
  clearSecret: "Clear stored secret",
  enabled: "Enabled",
  disabled: "Disabled",
  probe: "Probe",
  tools: "Tools",
  noTools: "No tools reported yet. Click Probe to inspect.",
  noServers: "No MCP servers registered yet.",
  confirmDeleteServer: "Delete this MCP server registration?",
  healthy: "Healthy",
  unreachable: "Unreachable",
  error: "Error",
  unknown: "Unknown",
  clients: "Application MCP clients",
  issueClient: "Issue client token",
  clientName: "Application / client name",
  allowedServers: "Authorized MCP servers",
  noClients: "No MCP client tokens issued yet.",
  issuedOnce:
    "Copy this token and client JSON config now. The token is shown once.",
  dismiss: "Dismiss",
  copyConfig: "Copy JSON config",
  copied: "Copied to clipboard.",
  revoke: "Revoke",
  revoked: "Revoked",
  active: "Active",
  delete: "Delete",
  confirmDeleteClient: "Delete this MCP client record?",
  lastUsed: "Last used",
  never: "Never",
};

const zh: Record<keyof typeof en, string> = {
  hint: "统一注册白名单内的 MCP Server（Streamable HTTP 或 SSE），探测协议版本与工具列表，并按应用签发隔离的 Bearer 令牌，通过 /mcp/v1/{server_id} 受控访问指定服务器。",
  allowlist: "允许的 MCP 目标白名单（NEXUS_MCP_TARGETS）",
  allowlistEmpty:
    "尚未配置 MCP 白名单。请在服务端环境变量中设置 NEXUS_MCP_TARGETS。",
  servers: "MCP 服务器",
  addServer: "注册 MCP 服务器",
  editServer: "编辑 MCP 服务器",
  serverName: "服务器名称",
  transport: "传输协议",
  streamableHttp: "Streamable HTTP",
  sse: "SSE",
  url: "服务端点 URL",
  authHeader: "认证请求头名（可选）",
  authSecret: "认证密钥 / 令牌值（可选）",
  keepSecret: "服务器地址不变时，留空可保留凭据。",
  clearSecret: "清除已保存凭据",
  enabled: "已启用",
  disabled: "已停用",
  probe: "健康探测",
  tools: "工具清单",
  noTools: "暂未获取到工具列表，请点击「健康探测」。",
  noServers: "尚未注册任何 MCP 服务器。",
  confirmDeleteServer: "确认删除该 MCP 服务器注册记录？",
  healthy: "健康",
  unreachable: "不可达",
  error: "异常",
  unknown: "未探测",
  clients: "应用客户端令牌",
  issueClient: "签发客户端令牌",
  clientName: "应用 / 客户端名称",
  allowedServers: "授权访问的 MCP 服务器",
  noClients: "尚未签发任何 MCP 客户端令牌。",
  issuedOnce: "请立即复制以下令牌及客户端 JSON 配置片段，该令牌仅展示一次。",
  dismiss: "隐藏",
  copyConfig: "复制 JSON 配置",
  copied: "已复制到剪贴板。",
  revoke: "吊销",
  revoked: "已吊销",
  active: "有效",
  delete: "删除",
  confirmDeleteClient: "确认删除该 MCP 客户端记录？",
  lastUsed: "最近使用",
  never: "从未使用",
};

const c = (key: keyof typeof en) => (language === "zh-CN" ? zh : en)[key];

function statusTone(state: string): "good" | "bad" | "warn" | "muted" {
  if (state === "healthy") return "good";
  if (state === "unreachable" || state === "error") return "bad";
  return "muted";
}

function statusLabel(state: string): string {
  if (state === "healthy") return c("healthy");
  if (state === "unreachable") return c("unreachable");
  if (state === "error") return c("error");
  return c("unknown");
}

function buildClientConfig(issued: IssuedClient, servers: Server[]): string {
  const origin = window.location.origin;
  const mcpServers: Record<string, unknown> = {};
  for (const sid of issued.allowed_server_ids) {
    const match = servers.find((s) => s.id === sid);
    const key = match ? match.name : sid;
    mcpServers[key] = {
      url: `${origin}/mcp/v1/${sid}`,
      headers: {
        Authorization: `Bearer ${issued.token}`,
      },
    };
  }
  return JSON.stringify({ mcpServers }, null, 2);
}

export function McpConsole() {
  const client = useQueryClient();
  const registry = useQuery({
    queryKey: ["mcp-servers"],
    queryFn: ({ signal }) => api<Registry>("/mcp/servers", { signal }),
  });
  const clients = useQuery({
    queryKey: ["mcp-clients"],
    queryFn: ({ signal }) => api<Client[]>("/mcp/clients", { signal }),
  });

  const [editing, setEditing] = useState<Server | null>(null);
  const [showServerForm, setShowServerForm] = useState(false);
  const [name, setName] = useState("");
  const [transport, setTransport] = useState<"streamable_http" | "sse">(
    "streamable_http",
  );
  const [url, setUrl] = useState("");
  const [authHeader, setAuthHeader] = useState("");
  const [authSecret, setAuthSecret] = useState("");
  const [clearSecret, setClearSecret] = useState(false);
  const [enabled, setEnabled] = useState(true);

  const [clientName, setClientName] = useState("");
  const [selectedServerIds, setSelectedServerIds] = useState<string[]>([]);
  const [issued, setIssued] = useState<IssuedClient | null>(null);
  const [copyNotice, setCopyNotice] = useState(false);

  const openCreate = () => {
    setEditing(null);
    setName("");
    setTransport("streamable_http");
    setUrl("");
    setAuthHeader("");
    setAuthSecret("");
    setClearSecret(false);
    setEnabled(true);
    setShowServerForm(true);
  };

  const openEdit = (server: Server) => {
    setEditing(server);
    setName(server.name);
    setTransport(server.transport);
    setUrl(server.url);
    setAuthHeader(server.auth_header_name ?? "");
    setAuthSecret("");
    setClearSecret(false);
    setEnabled(server.enabled);
    setShowServerForm(true);
  };

  const saveServer = useMutation({
    mutationFn: () => {
      if (editing) {
        const body: Schema["McpServerUpdate"] = {
          name,
          transport,
          url,
          auth_header_name: authHeader.trim() || null,
          auth_secret: authSecret || null,
          clear_auth_secret: clearSecret,
          enabled,
        };
        return api<Server>(`/mcp/servers/${editing.id}`, {
          method: "PUT",
          body,
        });
      }
      const body: Schema["McpServerInput"] = {
        name,
        transport,
        url,
        auth_header_name: authHeader.trim() || null,
        auth_secret: authSecret || null,
        enabled,
      };
      return api<Server>("/mcp/servers", { method: "POST", body });
    },
    onSuccess: () => {
      setShowServerForm(false);
      setEditing(null);
      void client.invalidateQueries({ queryKey: ["mcp-servers"] });
    },
  });

  const deleteServer = useMutation({
    mutationFn: (id: string) =>
      api<void>(`/mcp/servers/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["mcp-servers"] });
      void client.invalidateQueries({ queryKey: ["mcp-clients"] });
    },
  });

  const probeServer = useMutation({
    mutationFn: (id: string) =>
      api<Server>(`/mcp/servers/${id}/probe`, { method: "POST" }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["mcp-servers"] });
    },
  });

  const issueClient = useMutation({
    mutationFn: () =>
      api<IssuedClient>("/mcp/clients", {
        method: "POST",
        body: {
          name: clientName,
          allowed_server_ids: selectedServerIds,
        } satisfies Schema["McpClientInput"],
      }),
    onSuccess: (created) => {
      setIssued(created);
      setCopyNotice(false);
      setClientName("");
      setSelectedServerIds([]);
      void client.invalidateQueries({ queryKey: ["mcp-clients"] });
    },
  });

  const revokeClient = useMutation({
    mutationFn: (id: string) =>
      api<Client>(`/mcp/clients/${id}/revoke`, { method: "POST" }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["mcp-clients"] });
    },
  });

  const deleteClient = useMutation({
    mutationFn: (id: string) =>
      api<void>(`/mcp/clients/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["mcp-clients"] });
    },
  });

  const servers = registry.data?.servers ?? [];
  const allowlist = registry.data?.allowlist ?? [];

  return (
    <div className="stack">
      <section className="panel editor">
        <p className="muted">{c("hint")}</p>
        <p className="muted" style={{ marginTop: "0.5rem" }}>
          <strong>{c("allowlist")}:</strong>{" "}
          {allowlist.length > 0 ? (
            allowlist.map((entry) => (
              <code key={entry} style={{ marginInlineEnd: "0.45rem" }}>
                {entry}
              </code>
            ))
          ) : (
            <span>{c("allowlistEmpty")}</span>
          )}
        </p>
      </section>

      <section className="panel editor">
        <div className="panel-head">
          <h2>{c("servers")}</h2>
          <button type="button" className="button primary" onClick={openCreate}>
            {c("addServer")}
          </button>
        </div>

        {registry.isError && <ErrorBanner error={registry.error} />}
        {probeServer.isError && <ErrorBanner error={probeServer.error} />}
        {deleteServer.isError && <ErrorBanner error={deleteServer.error} />}

        {showServerForm && (
          <form
            className="form-grid"
            onSubmit={(e) => {
              e.preventDefault();
              saveServer.mutate();
            }}
          >
            <h3>{editing ? c("editServer") : c("addServer")}</h3>
            <label>
              {c("serverName")}
              <input
                required
                maxLength={100}
                value={name}
                onChange={(e) => setName(e.target.value)}
              />
            </label>
            <label>
              {c("transport")}
              <select
                value={transport}
                onChange={(e) =>
                  setTransport(e.target.value as "streamable_http" | "sse")
                }
              >
                <option value="streamable_http">{c("streamableHttp")}</option>
                <option value="sse">{c("sse")}</option>
              </select>
            </label>
            <label>
              {c("url")}
              <input
                type="url"
                required
                placeholder="http://127.0.0.1:8931/mcp"
                value={url}
                onChange={(e) => setUrl(e.target.value)}
              />
            </label>
            <label>
              {c("authHeader")}
              <input
                placeholder="Authorization"
                value={authHeader}
                onChange={(e) => setAuthHeader(e.target.value)}
              />
            </label>
            <label>
              {c("authSecret")}
              <input
                type="password"
                autoComplete="new-password"
                placeholder={editing?.has_auth_secret ? c("keepSecret") : ""}
                value={authSecret}
                onChange={(e) => setAuthSecret(e.target.value)}
              />
            </label>
            <label className="checkbox-row">
              <input
                type="checkbox"
                checked={enabled}
                onChange={(e) => setEnabled(e.target.checked)}
              />
              <span>{c("enabled")}</span>
            </label>
            {editing?.has_auth_secret && (
              <label className="checkbox-row">
                <input
                  type="checkbox"
                  checked={clearSecret}
                  onChange={(e) => setClearSecret(e.target.checked)}
                />
                <span>{c("clearSecret")}</span>
              </label>
            )}
            {saveServer.isError && <ErrorBanner error={saveServer.error} />}
            <div className="actions-row">
              <button
                className="button primary"
                disabled={saveServer.isPending}
              >
                {t("save")}
              </button>
              <button
                type="button"
                className="button"
                onClick={() => setShowServerForm(false)}
              >
                {t("cancel")}
              </button>
            </div>
          </form>
        )}

        {servers.length === 0 ? (
          <p className="muted">{c("noServers")}</p>
        ) : (
          <div className="lms-model-list">
            {servers.map((server) => (
              <article className="lms-model-card" key={server.id}>
                <div className="lms-model-head">
                  <div className="lms-model-title">
                    <strong>{server.name}</strong>
                    <Badge tone={statusTone(server.status)}>
                      {statusLabel(server.status)}
                    </Badge>
                    <Badge tone="muted">{server.transport}</Badge>
                    {!server.enabled && (
                      <Badge tone="warn">{c("disabled")}</Badge>
                    )}
                    {server.protocol_version && (
                      <code>v{server.protocol_version}</code>
                    )}
                    {server.last_latency_ms !== null && (
                      <small className="muted">
                        {server.last_latency_ms} ms
                      </small>
                    )}
                  </div>
                  <div className="actions-row">
                    <button
                      type="button"
                      className="small-button"
                      disabled={probeServer.isPending}
                      onClick={() => probeServer.mutate(server.id)}
                    >
                      {c("probe")}
                    </button>
                    <button
                      type="button"
                      className="small-button"
                      onClick={() => openEdit(server)}
                    >
                      {t("edit")}
                    </button>
                    <button
                      type="button"
                      className="small-button"
                      disabled={deleteServer.isPending}
                      onClick={() => {
                        if (window.confirm(c("confirmDeleteServer"))) {
                          deleteServer.mutate(server.id);
                        }
                      }}
                    >
                      {c("delete")}
                    </button>
                  </div>
                </div>
                <div className="lms-model-meta">
                  <code>{server.url}</code>
                  <span>
                    {c("tools")}: {server.tools.length}
                  </span>
                  {server.last_checked_at && (
                    <span className="muted">
                      <Timestamp
                        value={new Date(
                          server.last_checked_at * 1000,
                        ).toISOString()}
                      />
                    </span>
                  )}
                </div>
                {server.last_error && (
                  <p className="error-banner" role="alert">
                    {server.last_error}
                  </p>
                )}
                <details className="lms-preset-details">
                  <summary>
                    {c("tools")} ({server.tools.length})
                  </summary>
                  {server.tools.length === 0 ? (
                    <p className="muted">{c("noTools")}</p>
                  ) : (
                    <ul className="ai-list">
                      {server.tools.map((tool) => (
                        <li key={tool.name}>
                          <div>
                            <code>{tool.name}</code>
                            {tool.description && (
                              <small className="muted">
                                {tool.description}
                              </small>
                            )}
                          </div>
                        </li>
                      ))}
                    </ul>
                  )}
                </details>
              </article>
            ))}
          </div>
        )}
      </section>

      <section className="panel editor">
        <h2>{c("clients")}</h2>
        {clients.isError && <ErrorBanner error={clients.error} />}
        {issued && (
          <div className="appearance-notice" role="status">
            <p>
              <strong>{c("issuedOnce")}</strong>
            </p>
            <p>
              <code>{issued.token}</code>
            </p>
            <pre style={{ overflowX: "auto", marginTop: "0.5rem" }}>
              {buildClientConfig(issued, servers)}
            </pre>
            <div className="actions-row" style={{ marginTop: "0.5rem" }}>
              <button
                type="button"
                className="small-button"
                onClick={() => {
                  void navigator.clipboard
                    ?.writeText(buildClientConfig(issued, servers))
                    .then(() => setCopyNotice(true));
                }}
              >
                {c("copyConfig")}
              </button>
              <button
                type="button"
                className="small-button"
                onClick={() => setIssued(null)}
              >
                {c("dismiss")}
              </button>
              {copyNotice && <small>{c("copied")}</small>}
            </div>
          </div>
        )}

        <form
          className="form-grid"
          onSubmit={(e) => {
            e.preventDefault();
            issueClient.mutate();
          }}
        >
          <h3>{c("issueClient")}</h3>
          <label>
            {c("clientName")}
            <input
              required
              maxLength={100}
              value={clientName}
              onChange={(e) => setClientName(e.target.value)}
            />
          </label>
          <div>
            <small className="muted">{c("allowedServers")}</small>
            <div className="actions-row" style={{ marginTop: "0.35rem" }}>
              {servers.map((srv) => {
                const checked = selectedServerIds.includes(srv.id);
                return (
                  <label className="checkbox-row" key={srv.id}>
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={(e) =>
                        setSelectedServerIds((prev) =>
                          e.target.checked
                            ? [...prev, srv.id]
                            : prev.filter((id) => id !== srv.id),
                        )
                      }
                    />
                    <span>{srv.name}</span>
                  </label>
                );
              })}
            </div>
          </div>
          {issueClient.isError && <ErrorBanner error={issueClient.error} />}
          <div className="actions-row">
            <button
              className="button primary"
              disabled={issueClient.isPending || !clientName.trim()}
            >
              {c("issueClient")}
            </button>
          </div>
        </form>

        {(clients.data?.length ?? 0) === 0 ? (
          <p className="muted">{c("noClients")}</p>
        ) : (
          <ul className="ai-list">
            {(clients.data ?? []).map((item) => {
              const serverNames = item.allowed_server_ids
                .map((sid) => servers.find((s) => s.id === sid)?.name ?? sid)
                .join(", ");
              return (
                <li key={item.id}>
                  <div>
                    <strong>{item.name}</strong>{" "}
                    <code>{item.token_prefix}…</code>{" "}
                    <Badge tone={item.revoked_at ? "bad" : "good"}>
                      {item.revoked_at ? c("revoked") : c("active")}
                    </Badge>
                    <div>
                      <small className="muted">
                        {serverNames || "—"} · {c("lastUsed")}:{" "}
                        {item.last_used_at ? (
                          <Timestamp
                            value={new Date(
                              item.last_used_at * 1000,
                            ).toISOString()}
                          />
                        ) : (
                          c("never")
                        )}
                      </small>
                    </div>
                  </div>
                  <div className="actions-row">
                    {!item.revoked_at && (
                      <button
                        type="button"
                        className="small-button"
                        disabled={revokeClient.isPending}
                        onClick={() => revokeClient.mutate(item.id)}
                      >
                        {c("revoke")}
                      </button>
                    )}
                    <button
                      type="button"
                      className="small-button"
                      disabled={deleteClient.isPending}
                      onClick={() => {
                        if (window.confirm(c("confirmDeleteClient"))) {
                          deleteClient.mutate(item.id);
                        }
                      }}
                    >
                      {c("delete")}
                    </button>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </section>
    </div>
  );
}
