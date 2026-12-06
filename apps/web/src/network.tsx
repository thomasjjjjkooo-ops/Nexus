import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import type { FormEvent, ReactNode } from "react";
import type { components } from "@nexus/contracts";
import { api } from "./api";
import { Badge, ErrorBanner } from "./common";
import { language, t } from "./copy";
import { QuickEgress, QuickIngress } from "./network_presets";
import { ComfyFrpSetup, PeerRelaySetup } from "./network_relay";

type State = components["schemas"]["NetworkState"];
type Policy = Required<State["policy"]>;
type Rule = Policy["routes"][number];
type Node = Policy["nodes"][number];
type Group = Policy["groups"][number];
type Change = components["schemas"]["ConfigDiff"];
type Certificate = components["schemas"]["TlsStatus"];
type Probe = components["schemas"]["ConnectionTest"];
const root = "/network";
const labels = {
  disabled: [
    "Enable the network Compose profile and Docker access to edit policy.",
    "启用网络 Compose 配置和 Docker 管理后，即可编辑策略。",
  ],
  ingress: ["Ingress routes", "入站规则"],
  domain: ["Domain", "域名"],
  target: ["Target service", "目标服务"],
  path: ["Path prefix", "路径前缀"],
  tls: ["TLS mode", "TLS 模式"],
  internal: ["Local Caddy CA", "Caddy 本地 CA"],
  public: ["Public ACME", "公网 ACME"],
  permission: ["Allowed client CIDRs", "允许的客户端 CIDR"],
  logs: ["Enable access logs for this domain", "为该域名启用访问日志"],
  authRequired: [
    "Require Nexus login (universal login page)",
    "启用 Nexus 通用登录保护（为无登录应用添加账号密码验证）",
  ],
  authBadge: ["Nexus login", "Nexus 登录保护"],
  authRoles: [
    "Allowed roles (leave empty for all Nexus users)",
    "允许登录的角色（留空允许所有已登录角色）",
  ],
  authBypassPaths: [
    "Auth bypass paths (comma-separated, e.g. /dav/*, /d/*, /p/*)",
    "免登录放行路径（逗号分隔，例如 /dav/*, /d/*, /p/*）",
  ],
  fillOpenListBypass: [
    "Fill OpenList WebDAV & direct links",
    "填入 OpenList WebDAV 与直链路径",
  ],
  streamProxy: [
    "Streaming / large-file passthrough (flush_interval -1)",
    "流媒体与大文件无缓冲透传（flush_interval -1）",
  ],
  streamBadge: ["Stream", "流式透传"],
  certificate: ["Check certificate", "检查证书"],
  proxyNodes: ["Proxy nodes", "代理节点"],
  endpoint: ["Allowed endpoint", "允许的端点"],
  protocol: ["Protocol", "协议"],
  credentials: ["Credential reference", "凭据引用"],
  none: ["None", "无"],
  groups: ["Proxy groups", "代理组"],
  members: ["Members", "成员"],
  selected: ["Selected member", "使用的成员"],
  direct: ["Direct", "直连"],
  outbound: ["Application egress", "应用出站"],
  test: ["Test active policy", "测试当前生效策略"],
  remove: ["Remove", "移除"],
  stage: ["Save to draft", "保存到草稿"],
  review: ["Review changes", "检查配置差异"],
  apply: ["Apply configuration", "应用配置"],
  discard: ["Discard draft", "放弃草稿"],
  restore: ["Restore previous configuration", "恢复上一份配置"],
  changed: ["Unapplied changes", "有未应用的改动"],
  current: ["Active revision", "生效版本"],
  empty: ["No rendered changes.", "生成配置无差异。"],
  status: ["Last apply", "上次应用结果"],
  ready: ["Ready", "就绪"],
  applying: ["Applying", "正在应用"],
  applied: ["Applied", "已应用"],
  rolled_back: ["Rolled back", "已回滚"],
  present: ["Certificate found", "已获取证书"],
  http: ["HTTP", "HTTP"],
  unavailable: ["Certificate unavailable", "暂未获得证书"],
  invalid_dates: ["Certificate out of date", "证书不在有效期内"],
  mismatch: ["Certificate does not match the domain", "证书域名不匹配"],
} as const;

const n = (key: keyof typeof labels) =>
  labels[key][language === "zh-CN" ? 1 : 0];
const translated = (key: string) =>
  Object.hasOwn(labels, key) ? n(key as keyof typeof labels) : key;
function read(form: FormData, key: string) {
  return String(form.get(key) ?? "").trim();
}
function replace<T>(items: T[], index: number, value: T) {
  return index < 0
    ? [...items, value]
    : items.map((item, position) => (position === index ? value : item));
}
function remove<T>(items: T[], index: number) {
  return items.filter((_, position) => position !== index);
}
function Controls({
  editing,
  cancel,
  disabled,
}: {
  editing: boolean;
  cancel: () => void;
  disabled?: boolean;
}) {
  return (
    <div className="button-row">
      <button className="button" disabled={disabled}>
        {n("stage")}
      </button>
      {editing && (
        <button className="button" type="button" onClick={cancel}>
          {t("cancel")}
        </button>
      )}
    </div>
  );
}
function Item({
  title,
  detail,
  edit,
  discard,
  children,
}: {
  title: string;
  detail: string;
  edit: () => void;
  discard: () => void;
  children?: ReactNode;
}) {
  return (
    <li>
      <div>
        <strong>{title}</strong>
        <small>{detail}</small>
        {children}
      </div>
      <div className="row-actions">
        <button className="small-button" type="button" onClick={edit}>
          {t("edit")}
        </button>
        <button className="small-button" type="button" onClick={discard}>
          {n("remove")}
        </button>
      </div>
    </li>
  );
}
function Routes({
  state,
  items,
  update,
}: {
  state: State;
  items: Rule[];
  update: (routes: Rule[]) => void;
}) {
  const [editing, setEditing] = useState(-1);
  const previous = items[editing];
  const [authEnabled, setAuthEnabled] = useState(
    Boolean(previous?.auth_required),
  );
  const [bypassText, setBypassText] = useState(
    previous?.auth_bypass_paths?.join(", ") ?? "",
  );
  const [streamProxy, setStreamProxy] = useState(
    Boolean(previous?.stream_proxy),
  );
  const check = useMutation({
    mutationFn: (domain: string) =>
      api<Certificate>(root + "/tls/" + encodeURIComponent(domain)),
  });
  function startEdit(index: number) {
    setEditing(index);
    setAuthEnabled(Boolean(items[index]?.auth_required));
    setBypassText(items[index]?.auth_bypass_paths?.join(", ") ?? "");
    setStreamProxy(Boolean(items[index]?.stream_proxy));
  }
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const requireAuth = form.has("auth_required");
    const authRoles = requireAuth
      ? (form.getAll("auth_role").map(String) as NonNullable<
          Rule["auth_roles"]
        >)
      : [];
    const authBypassPaths = requireAuth
      ? bypassText
          .split(/[\s,]+/)
          .map((item) => item.trim())
          .filter(Boolean)
      : [];
    update(
      replace(items, editing, {
        domain: read(form, "domain"),
        target: read(form, "target"),
        path: read(form, "path") || "/",
        tls: read(form, "tls") as Rule["tls"],
        allow: read(form, "allow")
          .split(/[\s,]+/)
          .filter(Boolean),
        access_log: form.has("logs"),
        auth_required: requireAuth,
        auth_roles: authRoles,
        ...(authBypassPaths.length > 0
          ? { auth_bypass_paths: authBypassPaths }
          : {}),
        stream_proxy: streamProxy,
      }),
    );
    event.currentTarget.reset();
    setEditing(-1);
    setAuthEnabled(false);
    setBypassText("");
    setStreamProxy(false);
  }

  return (
    <section className="panel editor">
      <h2>{n("ingress")}</h2>
      <ul className="ai-list">
        {items.map((item, index) => (
          <Item
            key={index}
            title={item.domain + (item.path ?? "/")}
            detail={
              (state.targets.find((target) => target.id === item.target)
                ?.name ?? item.target) +
              " · " +
              translated(item.tls ?? "internal") +
              (item.auth_required
                ? " · " +
                  n("authBadge") +
                  (item.auth_roles?.length
                    ? ` (${item.auth_roles.map((r) => t(r)).join(", ")})`
                    : "") +
                  (item.auth_bypass_paths?.length
                    ? ` [bypass: ${item.auth_bypass_paths.join(", ")}]`
                    : "")
                : "") +
              (item.stream_proxy ? " · " + n("streamBadge") : "")
            }
            edit={() => startEdit(index)}
            discard={() => {
              setEditing(-1);
              setAuthEnabled(false);
              update(remove(items, index));
            }}
          >
            {state.policy.routes?.some(
              (route) => route.domain === item.domain,
            ) && (
              <button
                className="small-button"
                type="button"
                onClick={() => check.mutate(item.domain)}
              >
                {n("certificate")}
              </button>
            )}
          </Item>
        ))}
      </ul>
      {check.data && (
        <p role="status">
          {check.data.domain} · {translated(check.data.state)}{" "}
          {check.data.expires_at &&
            new Date(check.data.expires_at).toLocaleString(language)}{" "}
          {check.data.issuer}
        </p>
      )}
      {check.isError && <ErrorBanner error={check.error} />}
      <form key={editing} className="ai-form" onSubmit={submit}>
        <div className="fields">
          <label>
            {n("domain")}
            <input
              name="domain"
              defaultValue={previous?.domain}
              placeholder="app.nexus.test"
              required
              maxLength={253}
            />
          </label>
          <label>
            {n("target")}
            <select name="target" defaultValue={previous?.target} required>
              {state.targets.map((target) => (
                <option key={target.id} value={target.id}>
                  {target.name}
                </option>
              ))}
            </select>
          </label>
          <label>
            {n("path")}
            <input
              name="path"
              defaultValue={previous?.path ?? "/"}
              maxLength={181}
            />
          </label>
          <label>
            {n("tls")}
            <select name="tls" defaultValue={previous?.tls ?? "internal"}>
              {(["http", "internal", "public"] as const).map((mode) => (
                <option key={mode} value={mode}>
                  {n(mode)}
                </option>
              ))}
            </select>
          </label>
          <label>
            {n("permission")}
            <input
              name="allow"
              defaultValue={previous?.allow?.join(", ")}
              placeholder="192.168.1.0/24"
            />
          </label>
        </div>
        <label className="network-checkbox">
          <input
            name="logs"
            type="checkbox"
            defaultChecked={previous?.access_log}
          />
          {n("logs")}
        </label>
        <label className="network-checkbox">
          <input
            name="stream_proxy"
            type="checkbox"
            checked={streamProxy}
            onChange={(event) => setStreamProxy(event.target.checked)}
          />
          {n("streamProxy")}
        </label>
        <label className="network-checkbox">
          <input
            name="auth_required"
            type="checkbox"
            checked={authEnabled}
            onChange={(event) => setAuthEnabled(event.target.checked)}
          />
          {n("authRequired")}
        </label>
        {authEnabled && (
          <>
            <fieldset className="network-members">
              <legend>{n("authRoles")}</legend>
              {(
                ["administrator", "operator", "developer", "viewer"] as const
              ).map((role) => (
                <label className="network-checkbox" key={role}>
                  <input
                    type="checkbox"
                    name="auth_role"
                    value={role}
                    defaultChecked={previous?.auth_roles?.includes(role)}
                  />
                  {t(role)}
                </label>
              ))}
            </fieldset>
            <label>
              {n("authBypassPaths")}
              <input
                name="auth_bypass_paths"
                value={bypassText}
                onChange={(event) => setBypassText(event.target.value)}
                placeholder="/dav/*, /d/*, /p/*"
              />
            </label>
            <div className="button-row">
              <button
                type="button"
                className="small-button"
                onClick={() => {
                  setBypassText("/dav/*, /d/*, /p/*");
                  setStreamProxy(true);
                }}
              >
                {n("fillOpenListBypass")}
              </button>
            </div>
          </>
        )}
        <Controls
          editing={editing >= 0}
          cancel={() => {
            setEditing(-1);
            setAuthEnabled(false);
            setBypassText("");
            setStreamProxy(false);
          }}
          disabled={!state.targets.length}
        />
      </form>
    </section>
  );
}
function Nodes({
  state,
  items,
  update,
}: {
  state: State;
  items: Node[];
  update: (nodes: Node[]) => void;
}) {
  const [editing, setEditing] = useState(-1);
  const previous = items[editing];
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const endpoint = state.endpoints[Number(read(form, "endpoint"))];
    if (!endpoint) return;
    update(
      replace(items, editing, {
        name: read(form, "name"),
        ...endpoint,
        protocol: read(form, "protocol") as Node["protocol"],
        credential: read(form, "credential") || null,
      }),
    );
    event.currentTarget.reset();
    setEditing(-1);
  }

  return (
    <section className="panel editor">
      <h2>{n("proxyNodes")}</h2>
      <ul className="ai-list">
        {items.map((item, index) => (
          <Item
            key={index}
            title={item.name}
            detail={item.protocol + " · " + item.host + ":" + item.port}
            edit={() => setEditing(index)}
            discard={() => {
              setEditing(-1);
              update(remove(items, index));
            }}
          />
        ))}
      </ul>
      <form key={editing} className="ai-form" onSubmit={submit}>
        <div className="fields">
          <label>
            {t("name")}
            <input
              name="name"
              defaultValue={previous?.name}
              required
              pattern="[a-z][a-z0-9\\-]{0,47}"
            />
          </label>
          <label>
            {n("endpoint")}
            <select
              name="endpoint"
              defaultValue={
                previous
                  ? state.endpoints.findIndex(
                      (endpoint) =>
                        endpoint.host === previous.host &&
                        endpoint.port === previous.port,
                    )
                  : undefined
              }
              required
            >
              {state.endpoints.map((endpoint, index) => (
                <option key={index} value={index}>
                  {endpoint.host}:{endpoint.port}
                </option>
              ))}
            </select>
          </label>
          <label>
            {n("protocol")}
            <select name="protocol" defaultValue={previous?.protocol ?? "http"}>
              <option value="http">HTTP</option>
              <option value="socks5">SOCKS5</option>
            </select>
          </label>
          <label>
            {n("credentials")}
            <select name="credential" defaultValue={previous?.credential ?? ""}>
              <option value="">{n("none")}</option>
              {state.credentials.map((key) => (
                <option key={key}>{key}</option>
              ))}
            </select>
          </label>
        </div>
        <Controls
          editing={editing >= 0}
          cancel={() => setEditing(-1)}
          disabled={!state.endpoints.length}
        />
      </form>
    </section>
  );
}
function Groups({
  items,
  nodes,
  update,
}: {
  items: Group[];
  nodes: Node[];
  update: (groups: Group[]) => void;
}) {
  const [editing, setEditing] = useState(-1);
  const previous = items[editing];
  const choices = ["direct", ...nodes.map((node) => node.name)];
  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    update(
      replace(items, editing, {
        name: read(form, "name"),
        members: form.getAll("member").map(String),
        selected: read(form, "selected"),
      }),
    );
    event.currentTarget.reset();
    setEditing(-1);
  }
  return (
    <section className="panel editor">
      <h2>{n("groups")}</h2>
      <ul className="ai-list">
        {items.map((item, index) => (
          <Item
            key={index}
            title={item.name}
            detail={item.members.join(", ") + " · " + translated(item.selected)}
            edit={() => setEditing(index)}
            discard={() => {
              setEditing(-1);
              update(remove(items, index));
            }}
          />
        ))}
      </ul>
      <form key={editing} className="ai-form" onSubmit={submit}>
        <div className="fields">
          <label>
            {t("name")}
            <input
              name="name"
              defaultValue={previous?.name}
              required
              pattern="[a-z][a-z0-9\\-]{0,47}"
            />
          </label>
          <label>
            {n("selected")}
            <select
              name="selected"
              defaultValue={previous?.selected ?? "direct"}
            >
              {choices.map((name) => (
                <option key={name} value={name}>
                  {translated(name)}
                </option>
              ))}
            </select>
          </label>
        </div>
        <fieldset className="network-members">
          <legend>{n("members")}</legend>
          {choices.map((name) => (
            <label className="network-checkbox" key={name}>
              <input
                type="checkbox"
                name="member"
                value={name}
                defaultChecked={
                  previous?.members.includes(name) ?? name === "direct"
                }
              />
              {translated(name)}
            </label>
          ))}
        </fieldset>
        <Controls editing={editing >= 0} cancel={() => setEditing(-1)} />
      </form>
    </section>
  );
}
function Egress({
  state,
  policy,
  update,
}: {
  state: State;
  policy: Policy;
  update: (value: Policy["assignments"]) => void;
}) {
  const test = useMutation({
    mutationFn: (application: string) =>
      api<Probe>(root + "/test/" + application, { method: "POST" }),
  });
  return (
    <section className="panel editor">
      <h2>{n("outbound")}</h2>
      <ul className="ai-list">
        {state.applications.map(({ id, engine }) => (
          <li key={id}>
            <label className="network-assignment">
              {id} · {engine}
              <select
                value={
                  policy.assignments[id as keyof Policy["assignments"]] ??
                  "direct"
                }
                onChange={(event) =>
                  update({ ...policy.assignments, [id]: event.target.value })
                }
              >
                <option value="direct">{n("direct")}</option>
                {policy.groups.map((group) => (
                  <option key={group.name}>{group.name}</option>
                ))}
              </select>
            </label>
            {state.probe_enabled && (
              <button
                className="small-button"
                type="button"
                disabled={test.isPending}
                onClick={() => test.mutate(id)}
              >
                {n("test")}
              </button>
            )}
          </li>
        ))}
      </ul>
      {test.data && (
        <p role="status">
          {test.data.application} · {test.data.duration_ms} ms
        </p>
      )}
      {test.isError && <ErrorBanner error={test.error} />}
    </section>
  );
}
function Draft({ state }: { state: State }) {
  const initial: Policy = {
    routes: state.policy.routes ?? [],
    nodes: state.policy.nodes ?? [],
    groups: state.policy.groups ?? [],
    assignments: state.policy.assignments ?? {},
  };
  const [edits, setEdits] = useState<{
    revision: number;
    policy: Policy;
    diff: Change[] | null;
  } | null>(null);
  const draft = edits?.revision === state.revision ? edits : null;
  const policy = draft?.policy ?? initial;
  const diff = draft?.diff ?? null;
  const changed = JSON.stringify(initial) !== JSON.stringify(policy);
  const cache = useQueryClient();
  const apply = useMutation({
    mutationFn: () =>
      api<State>(root + "/apply", {
        method: "POST",
        body: { revision: state.revision, policy, confirm: true },
      }),
    onSuccess: (fresh) => cache.setQueryData(["network"], fresh),
    onError: () => void cache.invalidateQueries({ queryKey: ["network"] }),
  });
  const preview = useMutation({
    mutationFn: () =>
      api<Change[]>(root + "/preview", {
        method: "POST",
        body: { revision: state.revision, policy },
      }),
    onSuccess: (changes) =>
      setEdits({ revision: state.revision, policy, diff: changes }),
  });
  const recover = useMutation({
    mutationFn: () => api<State>(root + "/recover", { method: "POST" }),
    onSuccess: (fresh) => cache.setQueryData(["network"], fresh),
  });
  const busy = preview.isPending || apply.isPending || recover.isPending;
  function update(value: Policy) {
    setEdits({ revision: state.revision, policy: value, diff: null });
    preview.reset();
    apply.reset();
  }

  return (
    <>
      <section className="panel editor network-status">
        <strong>
          {n("current")} {state.revision}
        </strong>
        <span>
          {n("status")} · {translated(state.result)}
        </span>
        {changed && <Badge>{n("changed")}</Badge>}
        {state.pending && (
          <button
            className="button"
            disabled={busy}
            onClick={() => recover.mutate()}
          >
            {n("restore")}
          </button>
        )}
        {recover.isError && <ErrorBanner error={recover.error} />}
      </section>
      <div className="ai-grid">
        <QuickIngress
          state={state}
          policy={policy}
          stage={update}
          disabled={busy || state.pending}
        />
        <QuickEgress
          state={state}
          policy={policy}
          stage={update}
          disabled={busy || state.pending}
        />
      </div>
      <div className="ai-grid">
        <PeerRelaySetup />
        <ComfyFrpSetup
          routes={policy.routes}
          targetAvailable={state.targets.some(({ id }) => id === "comfyui")}
          disabled={busy || state.pending}
          stage={(route) =>
            update({ ...policy, routes: [...policy.routes, route] })
          }
        />
      </div>
      <fieldset
        key={state.revision}
        className="network-editor"
        disabled={busy || state.pending}
      >
        <div className="ai-grid">
          <Routes
            state={state}
            items={policy.routes}
            update={(routes) => update({ ...policy, routes })}
          />
          <Egress
            state={state}
            policy={policy}
            update={(assignments) => update({ ...policy, assignments })}
          />
          <Nodes
            state={state}
            items={policy.nodes}
            update={(nodes) => update({ ...policy, nodes })}
          />
          <Groups
            items={policy.groups}
            nodes={policy.nodes}
            update={(groups) => update({ ...policy, groups })}
          />
        </div>
        <section className="panel editor">
          <h2>{n("review")}</h2>
          {diff &&
            (diff.some((entry) => entry.text) ? (
              diff
                .filter((entry) => entry.text)
                .map((entry) => (
                  <details key={entry.engine} open className="network-diff">
                    <summary>{entry.engine}</summary>
                    <pre>{entry.text}</pre>
                  </details>
                ))
            ) : (
              <p>{n("empty")}</p>
            ))}
          {preview.isError && <ErrorBanner error={preview.error} />}
          {apply.isError && <ErrorBanner error={apply.error} />}
          <div className="button-row">
            <button
              className="button"
              disabled={!changed}
              onClick={() => preview.mutate()}
            >
              {n("review")}
            </button>
            <button
              className="button primary"
              disabled={!diff || !changed}
              onClick={() => apply.mutate()}
            >
              {n("apply")}
            </button>
            <button
              className="button"
              disabled={!changed}
              onClick={() => update(initial)}
            >
              {n("discard")}
            </button>
          </div>
        </section>
      </fieldset>
    </>
  );
}
export function Network() {
  const request = useQuery({
    queryKey: ["network"],
    queryFn: ({ signal }) => api<State>(root, { signal }),
  });
  if (request.isError) return <ErrorBanner error={request.error} />;
  if (!request.data) return <p role="status">{t("loading")}</p>;
  if (!request.data.enabled) {
    return (
      <>
        <p className="panel editor">{n("disabled")}</p>
        <PeerRelaySetup />
      </>
    );
  }
  return <Draft state={request.data} />;
}
