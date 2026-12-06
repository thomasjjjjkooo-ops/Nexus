import { useState } from "react";
import type { components } from "@nexus/contracts";
import { language } from "./copy";
import { protectedIngress, routePresetState } from "./network_preset_config";
import { ConfigSnippet } from "./network_snippet";
import { comfyFrpConfig, peerRelayConfig } from "./network_relay_config";

type Rule = components["schemas"]["IngressRule"];

const l = (en: string, zh: string) => (language === "zh-CN" ? zh : en);

function PortField({
  label,
  value,
  onChange,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <label>
      {label}
      <input
        type="number"
        min={1}
        max={65535}
        value={value}
        onChange={(event) => onChange(event.target.value)}
      />
    </label>
  );
}

export function PeerRelaySetup() {
  const [relay, setRelay] = useState("");
  const [peers, setPeers] = useState("");
  const [port, setPort] = useState("40000");
  const plan = peerRelayConfig(relay, peers, port);
  return (
    <section className="panel editor">
      <h2>Tailscale Peer Relay</h2>
      <p>
        {l(
          "Use Tailscale 1.86 or newer on the VPS and both peers in the same tailnet.",
          "VPS 和通信两端须在同一 tailnet，且使用 Tailscale 1.86 或更新版本。",
        )}
      </p>
      <div className="fields">
        <label>
          {l("VPS tailnet hostname or tag", "VPS 的 Tailscale 主机名或标签")}
          <input
            value={relay}
            onChange={(event) => setRelay(event.target.value)}
            placeholder="tag:hk-relay"
            maxLength={67}
          />
        </label>
        <label>
          {l("Both peers’ hostnames or tags", "通信两端的主机名或标签")}
          <input
            value={peers}
            onChange={(event) => setPeers(event.target.value)}
            placeholder="home-comfy, remote-laptop"
            maxLength={1660}
          />
        </label>
        <PortField
          label={l("VPS UDP port", "VPS UDP 端口")}
          value={port}
          onChange={setPort}
        />
      </div>
      {plan ? (
        <>
          <p>
            {l(
              `Allow UDP ${plan.udpPort} on the VPS. Merge the grant into your existing tailnet grants. Then use tailscale ping and status on the remote device to verify the selected path.`,
              `在 VPS 放行 UDP ${plan.udpPort}，将授权规则合并到现有 tailnet 的 grants。再从远程设备用 tailscale ping 和 status 确认实际连接路径。`,
            )}
          </p>
          <ConfigSnippet
            key={plan.command}
            name={l("VPS command", "VPS 命令")}
            text={plan.command}
          />
          <ConfigSnippet
            key={plan.grant}
            name={l("Tailnet grant entry", "Tailnet 授权规则")}
            text={plan.grant}
          />
        </>
      ) : (
        <p>
          {l(
            "Enter the VPS selector, the participating peers separated by commas, and a valid UDP port to generate the configuration.",
            "填写 VPS 和通信设备的主机名或标签，设备之间用逗号分隔，再填有效的 UDP 端口，即可生成配置。",
          )}
        </p>
      )}
    </section>
  );
}

export function ComfyFrpSetup({
  routes,
  targetAvailable,
  disabled,
  stage,
}: {
  routes: Rule[];
  targetAvailable: boolean;
  disabled: boolean;
  stage: (route: Rule) => void;
}) {
  const [vps, setVps] = useState("");
  const [domain, setDomain] = useState("");
  const [tunnelPort, setTunnelPort] = useState("7000");
  const [mappedPort, setMappedPort] = useState("18443");
  const [ingressPort, setIngressPort] = useState("8443");
  const config = comfyFrpConfig(
    vps,
    domain,
    tunnelPort,
    mappedPort,
    ingressPort,
  );
  const plan = config && {
    ...config,
    rule: protectedIngress(config.host, "comfyui"),
  };
  const routeState = plan && routePresetState(routes, plan.rule);

  return (
    <section className="panel editor">
      <h2>FRP + Caddy · ComfyUI</h2>
      <p>
        {l(
          "Publish one ComfyUI hostname through the VPS. The tunnel connects to Nexus HTTPS and keeps Nexus login in front of ComfyUI.",
          "通过 VPS 发布一个 ComfyUI 域名。隧道连接家庭端 Nexus HTTPS 入口，由 Nexus 进行应用登录鉴权。",
        )}
      </p>
      <div className="fields">
        <label>
          {l("VPS DNS name or IPv4", "VPS 域名或 IPv4 地址")}
          <input
            value={vps}
            onChange={(event) => setVps(event.target.value)}
            placeholder="vps.example.com"
            maxLength={253}
          />
        </label>
        <label>
          {l("ComfyUI test hostname", "ComfyUI 测试域名")}
          <input
            value={domain}
            onChange={(event) => setDomain(event.target.value)}
            placeholder="comfy-test.example.com"
            maxLength={253}
          />
        </label>
        <PortField
          label={l("VPS FRP TCP port", "VPS FRP TCP 端口")}
          value={tunnelPort}
          onChange={setTunnelPort}
        />
        <PortField
          label={l("VPS loopback mapping port", "VPS 回环映射端口")}
          value={mappedPort}
          onChange={setMappedPort}
        />
        <PortField
          label={l("Nexus HTTPS host port", "Nexus HTTPS 宿主机端口")}
          value={ingressPort}
          onChange={setIngressPort}
        />
      </div>
      {!targetAvailable ? (
        <p>
          {l(
            "Enable the comfyui ingress target to stage this route.",
            "启用 comfyui 入站目标后即可添加这条规则。",
          )}
        </p>
      ) : !plan ? (
        <p>
          {l(
            "Enter a VPS address, a dedicated DNS hostname, and valid ports. Give FRP two distinct VPS ports other than 80 or 443.",
            "填写 VPS 地址、独立测试域名和有效端口。FRP 的两个 VPS 端口须各不相同，且避开 80 和 443。",
          )}
        </p>
      ) : routeState === "conflict" ? (
        <p role="status">
          {l(
            "This hostname already has different ingress rules. Choose a dedicated hostname.",
            "该域名已有其他入站规则，请选择独立测试域名。",
          )}
        </p>
      ) : (
        <>
          {routeState === "protected" ? (
            <p role="status">
              {l(
                "Protected ComfyUI route is in the configuration. Apply the draft before enabling the public site.",
                "配置中已有带登录保护的 ComfyUI 规则。请确保草稿已应用，再启用公网入口。",
              )}
            </p>
          ) : (
            <button
              className="button"
              type="button"
              disabled={disabled}
              onClick={() => stage(plan.rule)}
            >
              {l(
                "Stage protected ComfyUI route",
                "将受保护的 ComfyUI 规则加入草稿",
              )}
            </button>
          )}
          <p>
            {l(
              `Use FRP 0.64 or newer. Put the FRP token and certificates in the referenced files, then point the test hostname at the VPS. Open TCP ${plan.bindPort} for FRP and keep its mapping on loopback.`,
              `使用 FRP 0.64 或更新版本。将 FRP 令牌和证书保存到配置引用的位置，再将测试域名指向 VPS。为 FRP 放行 TCP ${plan.bindPort}，映射端口保留在回环地址。`,
            )}
          </p>
          <ConfigSnippet
            key={plan.server}
            name={l("VPS · frps.toml", "VPS · frps.toml")}
            text={plan.server}
          />
          <ConfigSnippet
            key={plan.client}
            name={l("Home · frpc.toml", "家庭端 · frpc.toml")}
            text={plan.client}
          />
          <ConfigSnippet
            key={plan.edge}
            name={l("VPS · Caddy site block", "VPS · Caddy 站点配置")}
            text={plan.edge}
          />
        </>
      )}
    </section>
  );
}
