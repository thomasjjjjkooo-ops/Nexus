import { useState } from "react";
import type { components } from "@nexus/contracts";
import { language } from "./copy";
import { ConfigSnippet } from "./network_snippet";
import {
  ingressPresetConfig,
  routePresetState,
  stageEgressPreset,
  type IngressPreset,
  type NetworkPolicy,
} from "./network_preset_config";

type PresetProps = {
  state: components["schemas"]["NetworkState"];
  policy: NetworkPolicy;
  disabled: boolean;
  stage: (policy: NetworkPolicy) => void;
};

const l = (en: string, zh: string) => (language === "zh-CN" ? zh : en);

function ingressPresets() {
  return {
    local: {
      name: l("Local HTTPS", "本机 HTTPS"),
      hint: l(
        "Use the default loopback listener and trust the Caddy local CA on this device.",
        "使用默认的回环监听，并在本机信任 Caddy 本地 CA。",
      ),
    },
    private: {
      name: l("HTTPS for selected subnets", "指定网段 HTTPS"),
      hint: l(
        "Use an internal DNS name, a reachable private listener, and the Caddy local CA on client devices.",
        "配置内部域名和可达的私网监听地址，并在访问设备上信任 Caddy 本地 CA。",
      ),
    },
    public: {
      name: l("Public HTTPS (ACME)", "公网 HTTPS（ACME）"),
      hint: l(
        "Point public DNS at this Caddy and forward ports 80 and 443 before applying.",
        "先将公网域名指向这台 Caddy，并转发 80 和 443 端口，再应用配置。",
      ),
    },
    cloudflare: {
      name: "Cloudflare Tunnel",
      hint: l(
        "Run cloudflared on the Nexus host. Use the local HTTPS port and trust the Caddy local CA in cloudflared.",
        "在 Nexus 宿主机运行 cloudflared，通过本机 HTTPS 端口接入，并在 cloudflared 中信任 Caddy 本地 CA。",
      ),
    },
  };
}

export function QuickIngress({ state, policy, disabled, stage }: PresetProps) {
  const [mode, setMode] = useState<IngressPreset>("local");
  const [selectedTarget, setTarget] = useState("");
  const [domain, setDomain] = useState("");
  const [cidrs, setCidrs] = useState("");
  const [port, setPort] = useState("8443");
  const [webdavBypass, setWebdavBypass] = useState(false);
  const availableTarget = selectedTarget
    ? state.targets.find(({ id }) => id === selectedTarget)
    : state.targets[0];
  const target = availableTarget?.id ?? "";
  const hostname =
    mode === "local" && target ? `${target}.nexus.localhost` : domain;
  const presets = ingressPresets();
  const plan = ingressPresetConfig(
    mode,
    target,
    hostname,
    cidrs,
    port,
    webdavBypass,
  );
  const routeState = plan ? routePresetState(policy.routes, plan.rule) : null;

  return (
    <section className="panel editor">
      <h2>{l("Quick app access", "应用访问预设")}</h2>
      <form
        className="ai-form"
        onSubmit={(event) => {
          event.preventDefault();
          if (plan && routeState === "available" && !disabled) {
            stage({ ...policy, routes: [...policy.routes, plan.rule] });
          }
        }}
      >
        <div className="fields">
          <label>
            {l("Access preset", "访问方式")}
            <select
              value={mode}
              onChange={(event) => setMode(event.target.value as IngressPreset)}
            >
              {(Object.keys(presets) as IngressPreset[]).map((value) => (
                <option key={value} value={value}>
                  {presets[value].name}
                </option>
              ))}
            </select>
          </label>
          <label>
            {l("App to publish", "要发布的应用")}
            <select
              value={target}
              onChange={(event) => setTarget(event.target.value)}
            >
              {!availableTarget && (
                <option value="">
                  {l("Select a configured target", "选择已配置的目标")}
                </option>
              )}
              {state.targets.map(({ id, name }) => (
                <option key={id} value={id}>
                  {name}
                </option>
              ))}
            </select>
          </label>
          <label>
            {l("App hostname", "访问域名")}
            <input
              value={hostname}
              onChange={(event) => setDomain(event.target.value)}
              readOnly={mode === "local"}
              placeholder="app.example.com"
              maxLength={253}
              required
            />
          </label>
          {mode === "private" && (
            <label>
              {l("Client subnets (CIDR)", "客户端网段（CIDR）")}
              <input
                value={cidrs}
                onChange={(event) => setCidrs(event.target.value)}
                placeholder="192.168.1.0/24, fd00::/64"
                maxLength={1560}
                required
              />
            </label>
          )}
          {mode === "cloudflare" && (
            <label>
              {l("Nexus HTTPS port", "Nexus HTTPS 端口")}
              <input
                type="number"
                min="1"
                max="65535"
                value={port}
                onChange={(event) => setPort(event.target.value)}
                required
              />
            </label>
          )}
        </div>
        <label className="network-checkbox">
          <input
            type="checkbox"
            checked={webdavBypass}
            onChange={(event) => setWebdavBypass(event.target.checked)}
          />
          {l(
            "OpenList / WebDAV mode (bypass /dav/*, /d/*, /p/* from browser login & enable streaming)",
            "OpenList / WebDAV 兼容模式（放行 /dav/*、/d/*、/p/* 免浏览器跳转登录，并开启流式透传）",
          )}
        </label>
        <p className="muted">
          {presets[mode].hint}{" "}
          {l("Administrator sign-in is required.", "默认要求管理员登录。")}
        </p>
        {!plan && target && (hostname || mode === "local") && (
          <p role="status">
            {l(
              "Enter a valid hostname and any required subnets or port.",
              "请检查域名格式，以及所需的网段或端口。",
            )}
          </p>
        )}
        {routeState === "conflict" && (
          <p role="status">
            {l(
              "This hostname already has different ingress rules. Choose a dedicated hostname.",
              "该域名已有其他入站规则。请另外选择一个域名。",
            )}
          </p>
        )}
        {routeState === "protected" && (
          <p role="status">
            {l(
              "This protected route is already in the draft or active policy.",
              "此登录保护规则已在草稿或生效配置中。",
            )}
          </p>
        )}
        <div className="button-row">
          <button
            className="button"
            disabled={disabled || routeState !== "available"}
          >
            {l("Stage app access rule", "将应用访问规则加入草稿")}
          </button>
        </div>
      </form>
      {plan?.cloudflare && routeState === "protected" && (
        <>
          <p>
            {l(
              "Apply the Nexus rule first, then merge this hostname into your existing tunnel ingress before its last catch-all rule.",
              "先应用 Nexus 规则，再把此域名条目合并到现有隧道的兜底规则之前。",
            )}
          </p>
          <ConfigSnippet
            key={plan.cloudflare}
            name={l("cloudflared ingress YAML", "cloudflared 入站 YAML")}
            text={plan.cloudflare}
          />
        </>
      )}
    </section>
  );
}

function endpointKey({ host, port }: components["schemas"]["ProxyEndpoint"]) {
  return `${host.includes(":") ? `[${host}]` : host}:${port}`;
}

export function QuickEgress({ state, policy, disabled, stage }: PresetProps) {
  const [selectedApp, setApp] = useState("");
  const [mode, setMode] = useState<"direct" | "http" | "socks5">("direct");
  const [selectedEndpoint, setEndpoint] = useState("");
  const [credential, setCredential] = useState("");
  const app = selectedApp
    ? state.applications.find(({ id }) => id === selectedApp)
    : state.applications[0];
  const key =
    selectedEndpoint ||
    (state.endpoints.length === 1 ? endpointKey(state.endpoints[0]) : "");
  const endpoint = state.endpoints.find((item) => endpointKey(item) === key);
  const credentialAvailable =
    !credential || state.credentials.includes(credential);
  const proxy =
    mode !== "direct" && endpoint && credentialAvailable
      ? { ...endpoint, protocol: mode, credential: credential || null }
      : null;
  const plan =
    app && (mode === "direct" || proxy)
      ? stageEgressPreset(
          policy,
          app.id as keyof NetworkPolicy["assignments"],
          proxy,
        )
      : null;

  return (
    <section className="panel editor">
      <h2>{l("Quick application egress", "应用出站预设")}</h2>
      <form
        className="ai-form"
        onSubmit={(event) => {
          event.preventDefault();
          if (plan && plan !== policy && !disabled) stage(plan);
        }}
      >
        <div className="fields">
          <label>
            {l("App to configure", "要配置出站的应用")}
            <select
              value={app?.id ?? ""}
              onChange={(event) => setApp(event.target.value)}
            >
              {!app && (
                <option value="">
                  {l("Select an egress application", "选择出站应用")}
                </option>
              )}
              {state.applications.map(({ id, engine }) => (
                <option key={id} value={id}>
                  {id} · {engine}
                </option>
              ))}
            </select>
          </label>
          <label>
            {l("Egress preset", "出站方式")}
            <select
              value={mode}
              onChange={(event) => setMode(event.target.value as typeof mode)}
            >
              <option value="direct">{l("Direct", "直连")}</option>
              <option value="http">{l("HTTP proxy", "HTTP 代理")}</option>
              <option value="socks5">{l("SOCKS5 proxy", "SOCKS5 代理")}</option>
            </select>
          </label>
          {mode !== "direct" && (
            <>
              <label>
                {l("Authorized proxy endpoint", "已授权代理端点")}
                <select
                  value={endpoint ? key : ""}
                  onChange={(event) => setEndpoint(event.target.value)}
                  required
                >
                  <option value="">
                    {l("Select an endpoint", "选择端点")}
                  </option>
                  {state.endpoints.map((item) => (
                    <option key={endpointKey(item)}>{endpointKey(item)}</option>
                  ))}
                </select>
              </label>
              <label>
                {l("Proxy credential reference", "代理凭据引用")}
                <select
                  value={credential}
                  onChange={(event) => setCredential(event.target.value)}
                >
                  {!credentialAvailable && (
                    <option value={credential} disabled>
                      {l("Select an available credential", "选择可用的凭据")}
                    </option>
                  )}
                  <option value="">{l("None", "无")}</option>
                  {state.credentials.map((item) => (
                    <option key={item}>{item}</option>
                  ))}
                </select>
              </label>
            </>
          )}
        </div>
        {mode !== "direct" && !state.endpoints.length && (
          <p role="status">
            {l(
              "Set NEXUS_NETWORK_PROXY_ENDPOINTS in the API deployment to enable proxy presets.",
              "在 API 部署中设置 NEXUS_NETWORK_PROXY_ENDPOINTS 后即可使用代理预设。",
            )}
          </p>
        )}
        {plan === policy && (
          <p role="status">
            {l(
              "This app already uses the selected egress.",
              "此应用已使用所选出站方式。",
            )}
          </p>
        )}
        <div className="button-row">
          <button
            className="button"
            disabled={disabled || !plan || plan === policy}
          >
            {l("Stage application egress", "将应用出站规则加入草稿")}
          </button>
        </div>
      </form>
    </section>
  );
}
