import type { components } from "@nexus/contracts";
import { networkPort, qualifiedDomain } from "./network_relay_config";

type Schema = components["schemas"];
export type NetworkPolicy = Required<Schema["Policy"]>;
type Rule = Schema["IngressRule"];
type Proxy = Omit<Schema["ProxyNode"], "name">;

export type IngressPreset = "local" | "private" | "public" | "cloudflare";

const privateSuffix =
  /(?:\.(?:localhost|local|test|invalid|internal|onion|example)|\.home\.arpa)$/;

export const OPENLIST_WEBDAV_BYPASS = ["/dav/*", "/d/*", "/p/*"];

export function protectedIngress(
  domain: string,
  target: string,
  tls: Rule["tls"] = "internal",
  allow: string[] = [],
  options?: { webdavBypass?: boolean },
): Rule {
  return {
    domain,
    target,
    path: "/",
    tls,
    allow,
    access_log: false,
    auth_required: true,
    auth_roles: ["administrator"],
    stream_proxy: Boolean(options?.webdavBypass),
    ...(options?.webdavBypass
      ? {
          auth_bypass_paths: [...OPENLIST_WEBDAV_BYPASS],
        }
      : {}),
  };
}

export function ingressPresetConfig(
  mode: IngressPreset,
  target: string,
  hostname: string,
  networks: string,
  originPort: string,
  webdavBypass = false,
) {
  const domain = qualifiedDomain(hostname);
  const allow =
    mode === "private"
      ? [
          ...new Set(
            networks
              .toLowerCase()
              .split(/[\s,]+/)
              .filter(Boolean),
          ),
        ]
      : [];
  const tunnelPort = networkPort(originPort);
  if (
    !domain ||
    !target ||
    (mode === "local" && !domain.endsWith(".localhost")) ||
    ((mode === "public" || mode === "cloudflare") &&
      privateSuffix.test(domain)) ||
    (mode === "private" &&
      (!allow.length || allow.length > 24 || !allow.every(cidrInput))) ||
    (mode === "cloudflare" && !tunnelPort)
  )
    return null;

  const rule = protectedIngress(
    domain,
    target,
    mode === "public" ? "public" : "internal",
    allow,
    { webdavBypass },
  );
  const cloudflare =
    mode === "cloudflare"
      ? `ingress:
  - hostname: ${domain}
    service: https://127.0.0.1:${tunnelPort}
    originRequest:
      originServerName: ${domain}
      httpHostHeader: ${domain}
      caPool: /etc/cloudflared/nexus-ca.crt
  - service: http_status:404`
      : null;
  return { rule, cloudflare };
}

function cidrInput(value: string) {
  const match = /^([0-9a-f:.]+)\/([1-9][0-9]{0,2})$/.exec(value);
  if (!match) return false;
  const [, address, length] = match;
  if (address.includes(":")) {
    try {
      return (
        Number(length) <= 128 &&
        Boolean(new URL(`http://[${address}]`).hostname)
      );
    } catch {
      return false;
    }
  }
  const octets = address.split(".");
  return (
    Number(length) <= 32 &&
    octets.length === 4 &&
    octets.every(
      (octet) => /^(?:0|[1-9][0-9]{0,2})$/.test(octet) && Number(octet) <= 255,
    )
  );
}

export function routePresetState(routes: Rule[], rule: Rule) {
  const sameHost = routes.filter(
    (item) => qualifiedDomain(item.domain) === rule.domain,
  );
  if (sameHost.length === 0) return "available";
  const [current] = sameHost;
  const sameRoute =
    sameHost.length === 1 &&
    current.target === rule.target &&
    (current.path ?? "/") === rule.path &&
    (current.tls ?? "internal") === rule.tls &&
    current.auth_required &&
    current.auth_roles?.length === 1 &&
    current.auth_roles[0] === "administrator" &&
    JSON.stringify([...(current.allow ?? [])].sort()) ===
      JSON.stringify([...(rule.allow ?? [])].sort()) &&
    JSON.stringify([...(current.auth_bypass_paths ?? [])].sort()) ===
      JSON.stringify([...(rule.auth_bypass_paths ?? [])].sort()) &&
    Boolean(current.stream_proxy) === Boolean(rule.stream_proxy);
  return sameRoute ? "protected" : "conflict";
}

function availableName(base: string, used: Set<string>) {
  let name = base;
  let number = 2;
  while (used.has(name)) name = `${base}-${number++}`;
  return name;
}

export function stageEgressPreset(
  policy: NetworkPolicy,
  application: keyof NetworkPolicy["assignments"],
  proxy: Proxy | null,
): NetworkPolicy {
  const assigned = policy.assignments[application] ?? "direct";
  if (!proxy) {
    return assigned === "direct"
      ? policy
      : {
          ...policy,
          assignments: { ...policy.assignments, [application]: "direct" },
        };
  }

  const used = new Set(
    [...policy.nodes, ...policy.groups].map(({ name }) => name),
  );
  const matchingNodes = policy.nodes.filter(
    (node) =>
      node.host === proxy.host &&
      node.port === proxy.port &&
      node.protocol === proxy.protocol &&
      (node.credential ?? null) === (proxy.credential ?? null),
  );
  const currentGroup = policy.groups.find(({ name }) => name === assigned);
  if (matchingNodes.some(({ name }) => currentGroup?.selected === name))
    return policy;

  const matchingNode = matchingNodes[0];
  const node = matchingNode ?? {
    ...proxy,
    name: availableName(`quick-${application}-proxy`, used),
  };
  used.add(node.name);
  const otherAssignments = Object.entries(policy.assignments)
    .filter(([app]) => app !== application)
    .map(([, group]) => group);
  const matchingGroup =
    matchingNode &&
    policy.groups.find(
      (group) =>
        group.selected === node.name &&
        !otherAssignments.includes(group.name) &&
        group.members.every(
          (member) => member === node.name || member === "direct",
        ),
    );
  const group = matchingGroup || {
    name: availableName(`quick-${application}`, used),
    members: ["direct", node.name],
    selected: node.name,
  };
  return {
    ...policy,
    nodes: matchingNode ? policy.nodes : [...policy.nodes, node],
    groups: matchingGroup ? policy.groups : [...policy.groups, group],
    assignments: { ...policy.assignments, [application]: group.name },
  };
}
