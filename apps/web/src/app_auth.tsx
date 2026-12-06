import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import type { FormEvent } from "react";
import type { components } from "@nexus/contracts";
import { api } from "./api";
import { Badge, ErrorBanner, Timestamp } from "./common";
import { language, t } from "./copy";

type Schemas = components["schemas"];
type AppAuthAppView = Schemas["AppAuthAppView"];
type AppAuthAppInput = Schemas["AppAuthAppInput"];
type AppAuthSnippetsView = Schemas["AppAuthSnippetsView"];
type AppAuthSessionView = Schemas["AppAuthSessionView"];
type RoleName = AppAuthAppView["allowed_roles"][number];

const ALL_ROLES: RoleName[] = [
  "administrator",
  "operator",
  "developer",
  "viewer",
];

const TTL_OPTIONS = [
  { seconds: 3600, en: "1 hour", zh: "1 小时" },
  { seconds: 28800, en: "8 hours (default)", zh: "8 小时（默认）" },
  { seconds: 86400, en: "24 hours", zh: "24 小时" },
  { seconds: 604800, en: "7 days", zh: "7 天" },
];

const PRESETS: Array<{
  slug: string;
  name: string;
  descriptionEn: string;
  descriptionZh: string;
  host: string;
}> = [
  {
    slug: "comfyui",
    name: "ComfyUI",
    descriptionEn: "Node-based image & video generation studio",
    descriptionZh: "节点式 AI 图像与视频生成工作台",
    host: "comfy.nexus.local",
  },
  {
    slug: "qdrant",
    name: "Qdrant",
    descriptionEn: "Vector database dashboard",
    descriptionZh: "向量数据库管理界面",
    host: "qdrant.nexus.local",
  },
  {
    slug: "searxng",
    name: "SearXNG",
    descriptionEn: "Private metasearch engine",
    descriptionZh: "私有元搜索引擎",
    host: "search.nexus.local",
  },
  {
    slug: "kokoro-tts",
    name: "Kokoro TTS",
    descriptionEn: "Local text-to-speech web studio",
    descriptionZh: "本地语音合成 Web 界面",
    host: "tts.nexus.local",
  },
  {
    slug: "sillytavern",
    name: "SillyTavern",
    descriptionEn: "Local LLM chat frontend",
    descriptionZh: "本地大语言模型对话前端",
    host: "tavern.nexus.local",
  },
];

const en = {
  intro:
    "Add a unified Nexus username/password + TOTP MFA login screen in front of apps without native authentication (such as ComfyUI, Qdrant, or SearXNG). Works automatically with Nexus Network Rules (Caddy forward_auth) as well as external Caddy, Nginx, or Traefik proxies.",
  appsTitle: "Protected applications",
  quickPresets: "Quick templates",
  noApps: "No protected application login profiles configured yet.",
  name: "Display name",
  slug: "App slug",
  slugHint:
    "Lowercase letters, numbers, and hyphens (matches Caddy target ID).",
  description: "Login subtitle",
  ingressHost: "Ingress domain (optional)",
  sessionTtl: "Session lifetime",
  allowedRoles: "Allowed Nexus roles (leave empty to allow all roles)",
  allRoles: "All active roles",
  enabledLabel: "Enable login portal access",
  enabled: "Enabled",
  disabled: "Disabled",
  activeSessionsCol: "Sessions",
  rolesCol: "Allowed roles",
  createBtn: "Add protected app",
  saveBtn: "Save profile",
  previewBtn: "Preview login",
  snippetsBtn: "Proxy config",
  deleteConfirm: "Delete this login profile and revoke its active sessions?",
  snippetsTitle: "Reverse-proxy forward-auth config",
  snippetsHint:
    "If you use Nexus Network Rules, simply enable 'Require Nexus login' on the Caddy ingress route. For external proxies, copy the snippet below:",
  endpointsLabel: "Portal endpoints",
  copyBtn: "Copy snippet",
  copied: "Copied to clipboard.",
  sessionsTitle: "Active app login sessions",
  sessionsHint:
    "Sessions issued by the Nexus universal login portal are isolated from control-plane sessions and can be revoked immediately.",
  noSessions: "No active app login sessions.",
  revokeAll: "Revoke all",
  confirmRevokeAll: "Revoke all active app login portal sessions?",
  revoke: "Revoke",
  userCol: "User",
  appCol: "Application",
  hostCol: "Host / IP",
  lastSeenCol: "Last active",
  expiresCol: "Expires",
  actionsCol: "Actions",
};

const zh: Record<keyof typeof en, string> = {
  intro:
    "为 ComfyUI、Qdrant、SearXNG 等缺少原生登录界面的应用统一套上 Nexus 用户名/密码（含 TOTP 双因素认证）登录页面。支持在「网络规则」Caddy 入站中一键开启，也可接入外部 Caddy、Nginx 或 Traefik 反向代理。",
  appsTitle: "受保护的应用登录配置",
  quickPresets: "常用无登录应用预设",
  noApps: "尚未配置应用登录保护项。",
  name: "应用名称",
  slug: "应用标识（slug）",
  slugHint: "小写字母、数字与连字符（与网络规则目标名一致，如 comfyui）。",
  description: "登录页副标题",
  ingressHost: "访问域名（可选）",
  sessionTtl: "登录会话有效期",
  allowedRoles: "允许登录的 Nexus 角色（留空表示允许全部启用角色）",
  allRoles: "全部角色",
  enabledLabel: "启用登录放行",
  enabled: "已启用",
  disabled: "已停用",
  activeSessionsCol: "活跃会话",
  rolesCol: "允许角色",
  createBtn: "添加受保护应用",
  saveBtn: "保存配置",
  previewBtn: "预览登录页",
  snippetsBtn: "反代配置",
  deleteConfirm: "确定删除该应用登录配置并吊销其下所有活跃会话？",
  snippetsTitle: "反向代理通用登录配置（Forward Auth）",
  snippetsHint:
    "如使用 Nexus 内置「网络规则」，只需在对应 Caddy 入站规则勾选「启用 Nexus 通用登录保护」即可自动生效；如使用外部反代，可直接复制下方配置：",
  endpointsLabel: "网关端点",
  copyBtn: "复制配置",
  copied: "已复制到剪贴板。",
  sessionsTitle: "应用登录活跃会话",
  sessionsHint:
    "由通用登录页面签发的应用会话与控制台管理会话相互隔离，支持随时强制下线。",
  noSessions: "暂无活跃的应用登录会话。",
  revokeAll: "全部下线",
  confirmRevokeAll: "确定强制吊销所有应用登录会话？",
  revoke: "强制下线",
  userCol: "用户",
  appCol: "应用",
  hostCol: "域名 / IP",
  lastSeenCol: "最近活跃",
  expiresCol: "过期时间",
  actionsCol: "操作",
};

function c(key: keyof typeof en): string {
  return (language === "zh-CN" ? zh : en)[key];
}

function formatTtl(seconds: number): string {
  if (seconds % 86400 === 0) {
    const days = seconds / 86400;
    return language === "zh-CN" ? `${days} 天` : `${days}d`;
  }
  if (seconds % 3600 === 0) {
    const hours = seconds / 3600;
    return language === "zh-CN" ? `${hours} 小时` : `${hours}h`;
  }
  const mins = Math.round(seconds / 60);
  return language === "zh-CN" ? `${mins} 分钟` : `${mins}m`;
}

function SnippetsDrawer({
  app,
  onClose,
}: {
  app: AppAuthAppView;
  onClose: () => void;
}) {
  const [tab, setTab] = useState<"caddy" | "nginx" | "traefik">("caddy");
  const [copied, setCopied] = useState(false);
  const query = useQuery({
    queryKey: ["app-auth-snippets", app.id],
    queryFn: ({ signal }) =>
      api<AppAuthSnippetsView>(`/app-auth/apps/${app.id}/snippets`, { signal }),
  });

  const code = query.data ? query.data[tab] : "";

  async function copyCode() {
    if (!code) return;
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      setTimeout(() => setCopied(false), 2500);
    } catch {
      /* ignore clipboard denial */
    }
  }

  return (
    <section className="panel editor" aria-labelledby="snippets-title">
      <div className="panel-header">
        <h2 id="snippets-title">
          {c("snippetsTitle")} · {app.name}
        </h2>
        <button type="button" className="button" onClick={onClose}>
          {t("close")}
        </button>
      </div>
      <p className="muted">{c("snippetsHint")}</p>
      {query.isPending && <p role="status">{t("loading")}</p>}
      {query.isError && <ErrorBanner error={query.error} />}
      {query.data && (
        <>
          <p className="muted">
            <strong>{c("endpointsLabel")}:</strong>{" "}
            <code>{query.data.login_url}</code> ·{" "}
            <code>{query.data.verify_url}</code> ·{" "}
            <code>{query.data.logout_url}</code>
          </p>
          <div className="button-row" style={{ marginBottom: "0.75rem" }}>
            {(["caddy", "nginx", "traefik"] as const).map((engine) => (
              <button
                key={engine}
                type="button"
                className={tab === engine ? "button primary" : "button"}
                onClick={() => {
                  setTab(engine);
                  setCopied(false);
                }}
              >
                {engine === "caddy"
                  ? "Caddy"
                  : engine === "nginx"
                    ? "Nginx"
                    : "Traefik"}
              </button>
            ))}
            <button
              type="button"
              className="small-button"
              onClick={() => void copyCode()}
            >
              {copied ? c("copied") : c("copyBtn")}
            </button>
          </div>
          <pre data-testid="proxy-snippet-code">{code}</pre>
        </>
      )}
    </section>
  );
}

export function AppAuthConsole({ administrator }: { administrator: boolean }) {
  const client = useQueryClient();
  const [editing, setEditing] = useState<AppAuthAppView | null>(null);
  const [snippetApp, setSnippetApp] = useState<AppAuthAppView | null>(null);

  const [slug, setSlug] = useState("");
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [ingressHost, setIngressHost] = useState("");
  const [ttl, setTtl] = useState(28800);
  const [enabled, setEnabled] = useState(true);
  const [roles, setRoles] = useState<RoleName[]>([]);

  const appsQuery = useQuery({
    queryKey: ["app-auth-apps"],
    queryFn: ({ signal }) =>
      api<AppAuthAppView[]>("/app-auth/apps", { signal }),
  });

  const sessionsQuery = useQuery({
    queryKey: ["app-auth-sessions"],
    queryFn: ({ signal }) =>
      api<AppAuthSessionView[]>("/app-auth/sessions", { signal }),
    refetchInterval: 15000,
  });

  function resetForm() {
    setEditing(null);
    setSlug("");
    setName("");
    setDescription("");
    setIngressHost("");
    setTtl(28800);
    setEnabled(true);
    setRoles([]);
  }

  function loadForEdit(item: AppAuthAppView) {
    setEditing(item);
    setSlug(item.slug);
    setName(item.name);
    setDescription(item.description ?? "");
    setIngressHost(item.ingress_host ?? "");
    setTtl(item.session_ttl_seconds);
    setEnabled(item.enabled);
    setRoles(item.allowed_roles);
  }

  function applyPreset(preset: (typeof PRESETS)[number]) {
    setEditing(null);
    setSlug(preset.slug);
    setName(preset.name);
    setDescription(
      language === "zh-CN" ? preset.descriptionZh : preset.descriptionEn,
    );
    setIngressHost(preset.host);
    setTtl(28800);
    setEnabled(true);
    setRoles([]);
  }

  function toggleRole(role: RoleName) {
    setRoles((prev) =>
      prev.includes(role)
        ? prev.filter((item) => item !== role)
        : [...prev, role],
    );
  }

  const saveMutation = useMutation({
    mutationFn: (body: AppAuthAppInput) =>
      api<AppAuthAppView>(
        editing ? `/app-auth/apps/${editing.id}` : "/app-auth/apps",
        { method: editing ? "PUT" : "POST", body },
      ),
    onSuccess: () => {
      resetForm();
      void client.invalidateQueries({ queryKey: ["app-auth-apps"] });
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (id: string) =>
      api<void>(`/app-auth/apps/${id}`, { method: "DELETE" }),
    onSuccess: (_, id) => {
      if (snippetApp?.id === id) setSnippetApp(null);
      if (editing?.id === id) resetForm();
      void client.invalidateQueries({ queryKey: ["app-auth-apps"] });
      void client.invalidateQueries({ queryKey: ["app-auth-sessions"] });
    },
  });

  const revokeSessionMutation = useMutation({
    mutationFn: (sessionId: string) =>
      api<void>(`/app-auth/sessions/${sessionId}`, { method: "DELETE" }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["app-auth-sessions"] });
      void client.invalidateQueries({ queryKey: ["app-auth-apps"] });
    },
  });

  const revokeAllMutation = useMutation({
    mutationFn: () =>
      api<void>("/app-auth/sessions/revoke-all", { method: "POST", body: {} }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ["app-auth-sessions"] });
      void client.invalidateQueries({ queryKey: ["app-auth-apps"] });
    },
  });

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    saveMutation.mutate({
      slug: slug.trim().toLowerCase(),
      name: name.trim(),
      description: description.trim() || null,
      enabled,
      allowed_roles: roles,
      session_ttl_seconds: ttl,
      ingress_host: ingressHost.trim() || null,
    });
  }

  const apps = appsQuery.data ?? [];
  const sessions = sessionsQuery.data ?? [];

  return (
    <div className="stack">
      <section className="panel editor">
        <p className="muted" style={{ marginTop: 0 }}>
          {c("intro")}
        </p>
        {administrator && (
          <>
            <div
              className="row-actions"
              style={{ marginBottom: "1rem", flexWrap: "wrap" }}
            >
              <small className="muted">{c("quickPresets")}:</small>
              {PRESETS.map((preset) => (
                <button
                  key={preset.slug}
                  type="button"
                  className="small-button"
                  onClick={() => applyPreset(preset)}
                >
                  {preset.name}
                </button>
              ))}
            </div>
            <form onSubmit={handleSubmit}>
              <div className="fields">
                <label>
                  {c("name")}
                  <input
                    value={name}
                    onChange={(event) => setName(event.target.value)}
                    placeholder="ComfyUI"
                    required
                    maxLength={100}
                  />
                </label>
                <label>
                  {c("slug")}
                  <input
                    value={slug}
                    onChange={(event) => setSlug(event.target.value)}
                    placeholder="comfyui"
                    required
                    pattern="[a-z][a-z0-9\-]{0,47}"
                    maxLength={48}
                  />
                  <small className="muted">{c("slugHint")}</small>
                </label>
                <label>
                  {c("description")}
                  <input
                    value={description}
                    onChange={(event) => setDescription(event.target.value)}
                    maxLength={240}
                  />
                </label>
                <label>
                  {c("ingressHost")}
                  <input
                    value={ingressHost}
                    onChange={(event) => setIngressHost(event.target.value)}
                    placeholder="comfy.nexus.local"
                    maxLength={253}
                  />
                </label>
                <label>
                  {c("sessionTtl")}
                  <select
                    value={ttl}
                    onChange={(event) => setTtl(Number(event.target.value))}
                  >
                    {TTL_OPTIONS.map((opt) => (
                      <option key={opt.seconds} value={opt.seconds}>
                        {language === "zh-CN" ? opt.zh : opt.en}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              <fieldset
                className="network-members"
                style={{ marginTop: "0.75rem" }}
              >
                <legend>{c("allowedRoles")}</legend>
                {ALL_ROLES.map((role) => (
                  <label className="network-checkbox" key={role}>
                    <input
                      type="checkbox"
                      checked={roles.includes(role)}
                      onChange={() => toggleRole(role)}
                    />
                    {t(role)}
                  </label>
                ))}
              </fieldset>
              <label
                className="network-checkbox"
                style={{ marginTop: "0.6rem" }}
              >
                <input
                  type="checkbox"
                  checked={enabled}
                  onChange={(event) => setEnabled(event.target.checked)}
                />
                {c("enabledLabel")}
              </label>
              {saveMutation.isError && (
                <ErrorBanner error={saveMutation.error} />
              )}
              <div className="button-row" style={{ marginTop: "0.85rem" }}>
                <button
                  type="submit"
                  className="button primary"
                  disabled={saveMutation.isPending}
                >
                  {editing ? c("saveBtn") : c("createBtn")}
                </button>
                {editing && (
                  <button type="button" className="button" onClick={resetForm}>
                    {t("cancel")}
                  </button>
                )}
              </div>
            </form>
          </>
        )}
      </section>

      <section className="panel" aria-labelledby="app-auth-list-title">
        <div className="panel-header">
          <h2 id="app-auth-list-title">{c("appsTitle")}</h2>
        </div>
        {appsQuery.isError && <ErrorBanner error={appsQuery.error} />}
        {deleteMutation.isError && <ErrorBanner error={deleteMutation.error} />}
        {appsQuery.isPending && <p role="status">{t("loading")}</p>}
        {appsQuery.data && apps.length === 0 ? (
          <p className="empty">{c("noApps")}</p>
        ) : (
          <div className="table-scroll">
            <table className="applications-table" role="table">
              <thead>
                <tr>
                  <th scope="col">{c("appCol")}</th>
                  <th scope="col">{t("status")}</th>
                  <th scope="col">{c("rolesCol")}</th>
                  <th scope="col">{c("activeSessionsCol")}</th>
                  <th scope="col">{c("actionsCol")}</th>
                </tr>
              </thead>
              <tbody>
                {apps.map((item) => (
                  <tr key={item.id}>
                    <th scope="row">
                      <span>{item.name}</span>
                      <small>
                        <code>{item.slug}</code>
                        {item.ingress_host
                          ? ` · ${item.ingress_host}`
                          : ""} · {formatTtl(item.session_ttl_seconds)}
                      </small>
                    </th>
                    <td>
                      <Badge tone={item.enabled ? "good" : "muted"}>
                        {item.enabled ? c("enabled") : c("disabled")}
                      </Badge>
                    </td>
                    <td>
                      {item.allowed_roles.length === 0
                        ? c("allRoles")
                        : item.allowed_roles.map((role) => t(role)).join(", ")}
                    </td>
                    <td>{item.active_sessions}</td>
                    <td>
                      <div className="row-actions">
                        <a
                          className="small-button"
                          href={item.preview_url}
                          target="_blank"
                          rel="noopener noreferrer"
                        >
                          {c("previewBtn")}
                        </a>
                        {administrator && (
                          <>
                            <button
                              type="button"
                              className="small-button"
                              onClick={() => setSnippetApp(item)}
                            >
                              {c("snippetsBtn")}
                            </button>
                            <button
                              type="button"
                              className="small-button"
                              onClick={() => loadForEdit(item)}
                            >
                              {t("edit")}
                            </button>
                            <button
                              type="button"
                              className="small-button muted"
                              disabled={deleteMutation.isPending}
                              onClick={() => {
                                if (window.confirm(c("deleteConfirm"))) {
                                  deleteMutation.mutate(item.id);
                                }
                              }}
                            >
                              {t("remove")}
                            </button>
                          </>
                        )}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {snippetApp && (
        <SnippetsDrawer app={snippetApp} onClose={() => setSnippetApp(null)} />
      )}

      <section className="panel" aria-labelledby="app-auth-sessions-title">
        <div className="panel-header">
          <div>
            <h2 id="app-auth-sessions-title">{c("sessionsTitle")}</h2>
            <p className="muted" style={{ margin: "0.2rem 0 0" }}>
              {c("sessionsHint")}
            </p>
          </div>
          {administrator && sessions.length > 0 && (
            <button
              type="button"
              className="button"
              disabled={revokeAllMutation.isPending}
              onClick={() => {
                if (window.confirm(c("confirmRevokeAll"))) {
                  revokeAllMutation.mutate();
                }
              }}
            >
              {c("revokeAll")}
            </button>
          )}
        </div>
        {sessionsQuery.isError && <ErrorBanner error={sessionsQuery.error} />}
        {revokeSessionMutation.isError && (
          <ErrorBanner error={revokeSessionMutation.error} />
        )}
        {sessionsQuery.isPending && <p role="status">{t("loading")}</p>}
        {sessionsQuery.data && sessions.length === 0 ? (
          <p className="empty">{c("noSessions")}</p>
        ) : (
          <div className="table-scroll">
            <table className="applications-table" role="table">
              <thead>
                <tr>
                  <th scope="col">{c("userCol")}</th>
                  <th scope="col">{c("appCol")}</th>
                  <th scope="col">{c("hostCol")}</th>
                  <th scope="col">{c("lastSeenCol")}</th>
                  <th scope="col">{c("expiresCol")}</th>
                  <th scope="col">{c("actionsCol")}</th>
                </tr>
              </thead>
              <tbody>
                {sessions.map((sess) => (
                  <tr key={sess.id}>
                    <th scope="row">
                      <span>{sess.username}</span>
                      <small>{t(sess.role)}</small>
                    </th>
                    <td>{sess.app_slug ?? "—"}</td>
                    <td>
                      <span>{sess.host ?? "—"}</span>
                      {sess.client_ip && <small>{sess.client_ip}</small>}
                    </td>
                    <td>
                      <Timestamp value={sess.last_seen_at} />
                    </td>
                    <td>
                      <Timestamp value={sess.expires_at} />
                    </td>
                    <td>
                      <button
                        type="button"
                        className="small-button"
                        disabled={revokeSessionMutation.isPending}
                        onClick={() => revokeSessionMutation.mutate(sess.id)}
                      >
                        {c("revoke")}
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
