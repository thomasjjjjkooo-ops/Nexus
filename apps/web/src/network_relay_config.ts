const dnsLabel = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/;

export function dnsName(value: string) {
  const name = value.trim().toLowerCase().replace(/\.$/, "");
  const labels = name.split(".");
  return name.length <= 253 && labels.every((label) => dnsLabel.test(label))
    ? name
    : null;
}

export function qualifiedDomain(value: string) {
  const name = dnsName(value);
  if (!name) return null;
  const parts = name.split(".");
  const suffix = parts.at(-1) ?? "";
  return parts.length > 1 && /^[a-z]/.test(suffix) ? name : null;
}

export function networkPort(value: string) {
  return /^[0-9]{1,5}$/.test(value) &&
    Number(value) > 0 &&
    Number(value) <= 65535
    ? Number(value)
    : null;
}

export function peerRelayConfig(
  relay: string,
  participants: string,
  relayPort: string,
) {
  const destination = relay.trim().toLowerCase();
  const sources = [
    ...new Set(
      participants
        .trim()
        .toLowerCase()
        .split(/[\s,]+/),
    ),
  ];
  const selector = /^(?:tag:)?[a-z][a-z0-9-]{0,62}$/;
  const udpPort = networkPort(relayPort);
  if (
    !udpPort ||
    !selector.test(destination) ||
    sources.length > 24 ||
    !sources.every((source) => selector.test(source))
  ) {
    return null;
  }
  return {
    command: `sudo tailscale set --relay-server-port=${udpPort}`,
    grant: JSON.stringify(
      {
        src: sources,
        dst: [destination],
        app: { "tailscale.com/cap/relay": [] },
      },
      null,
      2,
    ),
    udpPort,
  };
}

export function comfyFrpConfig(
  vps: string,
  domain: string,
  tunnelPort: string,
  mappedPort: string,
  ingressPort: string,
) {
  const address = dnsName(vps);
  const host = qualifiedDomain(domain);
  const bindPort = networkPort(tunnelPort);
  const remotePort = networkPort(mappedPort);
  const localPort = networkPort(ingressPort);
  if (
    !address ||
    !host ||
    !bindPort ||
    !remotePort ||
    !localPort ||
    bindPort === remotePort ||
    [80, 443].some(
      (edgePort) => bindPort === edgePort || remotePort === edgePort,
    )
  ) {
    return null;
  }
  return {
    host,
    bindPort,
    localPort,
    server: `bindPort = ${bindPort}
proxyBindAddr = "127.0.0.1"
allowPorts = [{ single = ${remotePort} }]

auth.method = "token"
auth.tokenSource.type = "file"
auth.tokenSource.file.path = "/etc/frp/nexus-comfyui/token"
transport.tls.force = true
transport.tls.certFile = "/etc/frp/nexus-comfyui/relay.crt"
transport.tls.keyFile = "/etc/frp/nexus-comfyui/relay.key"`,
    client: `serverAddr = "${address}"
serverPort = ${bindPort}

auth.method = "token"
auth.tokenSource.type = "file"
auth.tokenSource.file.path = "./token"
transport.protocol = "tcp"
transport.tls.enable = true
transport.tls.serverName = "nexus-frp.internal"
transport.tls.trustedCaFile = "./relay-ca.crt"

[[proxies]]
name = "nexus-comfyui"
type = "tcp"
localIP = "127.0.0.1"
localPort = ${localPort}
remotePort = ${remotePort}`,
    edge: `${host} {
    reverse_proxy https://127.0.0.1:${remotePort} {
        header_up Host ${host}
        transport http {
            tls_server_name ${host}
            tls_trust_pool file /etc/caddy/nexus-comfyui-ca.crt
        }
    }
}`,
  };
}
