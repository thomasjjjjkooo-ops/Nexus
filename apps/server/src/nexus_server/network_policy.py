import hashlib
import ipaddress
import json
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from nexus_server.access import RoleName
from nexus_server.network import WebURL
from nexus_server.problem import ApiProblem

ENGINES = ("caddy", "mihomo", "singbox")
SERVICES = {
    "caddy": "nexus-ingress",
    "mihomo": "nexus-mihomo",
    "singbox": "nexus-singbox",
}
APPS = {"comfyui": ("mihomo", 17891), "code-server": ("singbox", 17892)}
Label = Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{0,47}$")]
Host = Annotated[str, Field(min_length=1, max_length=253)]
CIDR = Annotated[str, Field(max_length=64)]
DNS_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")


def hostname(value: str, *, domain=False) -> str:
    value = value.strip().lower().rstrip(".")
    if not domain:
        try:
            return str(ipaddress.ip_address(value))
        except ValueError:
            pass
    parts = value.split(".")
    if not all(DNS_LABEL.fullmatch(part) for part in parts) or (
        domain and (len(parts) < 2 or parts[-1].isdigit())
    ):
        raise ValueError("Use a valid DNS name.")
    return value


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Target(StrictModel):
    name: str = Field(min_length=1, max_length=100)
    url: WebURL
    health_path: str = Field(default="/", pattern=r"^/[A-Za-z0-9_./~-]{0,180}$")

    @field_validator("url")
    @classmethod
    def origin_only(cls, url):
        if url.path not in (None, "/"):
            raise ValueError("The target URL must be an origin.")
        return url


class ProxyEndpoint(StrictModel):
    host: Host
    port: int = Field(ge=1, le=65535)

    @field_validator("host")
    @classmethod
    def normalize(cls, value):
        return hostname(value)


class IngressRule(StrictModel):
    domain: Host
    target: Label
    path: str = Field(default="/", pattern=r"^/[A-Za-z0-9_/-]{0,180}$")
    tls: Literal["http", "internal", "public"] = "internal"
    allow: list[CIDR] = Field(default_factory=list, max_length=24)
    access_log: bool = False
    auth_required: bool = False
    auth_roles: list[RoleName] = Field(default_factory=list, max_length=4)

    @field_validator("domain")
    @classmethod
    def normalize_domain(cls, value):
        return hostname(value, domain=True)

    @field_validator("path")
    @classmethod
    def normalize_path(cls, value):
        if "//" in value:
            raise ValueError("Use a path prefix without repeated slashes.")
        return value.rstrip("/") or "/"

    @field_validator("allow")
    @classmethod
    def normalize_ips(cls, value):
        return list(dict.fromkeys(str(ipaddress.ip_network(item)) for item in value))

    @field_validator("auth_roles")
    @classmethod
    def normalize_auth_roles(cls, value: list[RoleName]) -> list[RoleName]:
        return list(dict.fromkeys(value))


class ProxyNode(ProxyEndpoint):
    name: Label
    protocol: Literal["http", "socks5"]
    credential: Label | None = None


class ProxyGroup(StrictModel):
    name: Label
    members: list[Label] = Field(min_length=1, max_length=24)
    selected: Label


class Policy(StrictModel):
    routes: list[IngressRule] = Field(default_factory=list, max_length=48)
    nodes: list[ProxyNode] = Field(default_factory=list, max_length=48)
    groups: list[ProxyGroup] = Field(default_factory=list, max_length=24)
    assignments: dict[Literal["comfyui", "code-server"], Label] = Field(
        default_factory=dict
    )


def invalid(message: str):
    raise ApiProblem(422, "network_policy_invalid", message)


def validate(
    policy: Policy, targets: dict, allowed: list[ProxyEndpoint], credentials: dict
):
    routes = set()
    tls_by_host = {}
    for route in policy.routes:
        if route.target not in targets:
            invalid(f"Ingress target {route.target} is not configured.")
        if route.path == "/__nexus_auth" or route.path.startswith("/__nexus_auth/"):
            invalid("The /__nexus_auth path prefix is reserved for Nexus login.")
        key = (route.domain, route.path)
        if key in routes:
            invalid(f"Duplicate route for {route.domain}{route.path}.")
        routes.add(key)
        if tls_by_host.setdefault(route.domain, route.tls) != route.tls:
            invalid(f"All routes for {route.domain} must use the same TLS mode.")
    nodes = {node.name for node in policy.nodes}
    groups = {group.name for group in policy.groups}
    if (
        len(nodes) != len(policy.nodes)
        or len(groups) != len(policy.groups)
        or nodes & groups
        or "direct" in nodes | groups
    ):
        invalid("Node and group names must be distinct. The name direct is reserved.")
    endpoints = {(entry.host, entry.port) for entry in allowed}
    for node in policy.nodes:
        if (node.host, node.port) not in endpoints:
            invalid(f"Endpoint for {node.name} is outside the proxy allowlist.")
        if node.credential is not None and node.credential not in credentials:
            invalid(f"Credential reference for {node.name} is unavailable.")
    for group in policy.groups:
        if (
            len(set(group.members)) != len(group.members)
            or set(group.members) - (nodes | {"direct"})
            or group.selected not in group.members
        ):
            invalid(f"Proxy group {group.name} has invalid members or selection.")
    if set(policy.assignments.values()) - (groups | {"direct"}):
        invalid("Application assignments must refer to a group or direct.")


def caddy_config(
    policy: Policy, targets: dict, *, auth_upstream: str = "http://api:8000"
) -> str:
    routes = {}
    for rule in policy.routes:
        routes.setdefault(rule.domain, []).append(rule)
    auth_base = auth_upstream.rstrip("/")
    parts = [
        "{\n\tadmin 127.0.0.1:2019\n\tpersist_config off\n\tskip_install_trust\n}",
        "",
    ]
    signature = hashlib.sha256(
        json.dumps(
            [rule.model_dump() for rule in policy.routes], sort_keys=True
        ).encode()
    ).hexdigest()[:20]
    parts.append(f':19080 {{\n\trespond /ready "{signature}"\n}}\n')
    for host, rules in sorted(routes.items()):
        mode = rules[0].tls
        scheme = "http" if mode == "http" else "https"
        parts.append(f"{scheme}://{host} {{")
        if mode == "internal":
            parts.append("\ttls internal")
        if any(rule.access_log for rule in rules):
            parts.append("\tlog")
        ordered = sorted(rules, key=lambda item: (-len(item.path), item.path))
        for index, rule in enumerate(ordered):
            if rule.path != "/":
                parts.append(f"\t@route{index} path {rule.path} {rule.path}/*")
            if rule.allow:
                parts.append(f"\t@permitted{index} remote_ip " + " ".join(rule.allow))
        parts.append("\troute {")
        if any(rule.auth_required for rule in ordered):
            parts.extend(
                [
                    "\t\thandle /__nexus_auth/* {",
                    f"\t\t\treverse_proxy {auth_base} {{",
                    "\t\t\t\theader_up Host api",
                    "\t\t\t\theader_up X-Forwarded-Host {http.request.host}",
                    "\t\t\t\theader_up X-Forwarded-Proto {http.request.scheme}",
                    "\t\t\t}",
                    "\t\t}",
                ]
            )
        for index, rule in enumerate(ordered):
            match = "" if rule.path == "/" else f" @route{index}"
            parts.append(f"\t\thandle{match} {{")
            upstream = str(targets[rule.target].url).rstrip("/")
            if rule.auth_required:
                roles_q = (
                    f"&roles={','.join(rule.auth_roles)}" if rule.auth_roles else ""
                )
                verify_uri = f"/__nexus_auth/verify?app={rule.target}{roles_q}"
                indent = "\t\t\t\t\t" if rule.allow else "\t\t\t"
                auth_block = [
                    f"{indent}request_header -X-Nexus-User",
                    f"{indent}request_header -X-Nexus-Role",
                    f"{indent}forward_auth {auth_base} {{",
                    f"{indent}\turi {verify_uri}",
                    f"{indent}\theader_up Host api",
                    f"{indent}\theader_up -Connection",
                    f"{indent}\theader_up -Upgrade",
                    f"{indent}\tcopy_headers X-Nexus-User X-Nexus-Role",
                    f"{indent}}}",
                    f"{indent}reverse_proxy {upstream}",
                ]
                if rule.allow:
                    parts.extend(
                        [
                            "\t\t\troute {",
                            f"\t\t\t\thandle @permitted{index} {{",
                            *auth_block,
                            "\t\t\t\t}",
                            "\t\t\t\trespond 403",
                            "\t\t\t}",
                        ]
                    )
                else:
                    parts.extend(auth_block)
            elif rule.allow:
                parts.extend(
                    [
                        "\t\t\troute {",
                        f"\t\t\t\treverse_proxy @permitted{index} {upstream}",
                        "\t\t\t\trespond 403",
                        "\t\t\t}",
                    ]
                )
            else:
                parts.append(f"\t\t\treverse_proxy {upstream}")
            parts.append("\t\t}")
        parts.append("\t}")
        parts.append("}\n")
    return "\n".join(parts)


def proxy_credentials(node: ProxyNode, credentials: dict) -> dict:
    if node.credential is None:
        return {}
    return credentials[node.credential]


def mihomo_config(policy: Policy, credentials: dict) -> dict:
    return {
        "log-level": "warning",
        "allow-lan": True,
        "mode": "rule",
        "profile": {"store-selected": False},
        "listeners": [
            {
                "name": app,
                "type": "http",
                "listen": "0.0.0.0",  # noqa: S104 - internal unexposed container port
                "port": port,
                "proxy": mihomo_name(policy.assignments.get(app, "direct")),
            }
            for app, (engine, port) in APPS.items()
            if engine == "mihomo"
        ],
        "proxies": [
            {
                "name": node.name,
                "type": node.protocol,
                "server": node.host,
                "port": node.port,
                **proxy_credentials(node, credentials),
            }
            for node in policy.nodes
        ],
        "proxy-groups": [
            {
                "name": group.name,
                "type": "select",
                "proxies": [
                    mihomo_name(name)
                    for name in [
                        group.selected,
                        *(item for item in group.members if item != group.selected),
                    ]
                ],
            }
            for group in policy.groups
        ],
        "rules": ["MATCH,DIRECT"],
    }


def mihomo_name(name: str) -> str:
    return "DIRECT" if name == "direct" else name


def singbox_config(policy: Policy, credentials: dict) -> dict:
    apps = [(app, port) for app, (engine, port) in APPS.items() if engine == "singbox"]
    return {
        "log": {"level": "warn"},
        "inbounds": [
            {
                "type": "http",
                "tag": app,
                "listen": "0.0.0.0",  # noqa: S104 - internal unexposed container port
                "listen_port": port,
            }
            for app, port in apps
        ],
        "outbounds": [
            {"type": "direct", "tag": "direct"},
            *[
                {
                    "tag": node.name,
                    "type": "socks" if node.protocol == "socks5" else "http",
                    "server": node.host,
                    "server_port": node.port,
                    **proxy_credentials(node, credentials),
                }
                for node in policy.nodes
            ],
            *[
                {
                    "type": "selector",
                    "tag": group.name,
                    "outbounds": group.members,
                    "default": group.selected,
                }
                for group in policy.groups
            ],
        ],
        "route": {
            "rules": [
                {
                    "inbound": [app],
                    "action": "route",
                    "outbound": policy.assignments.get(app, "direct"),
                }
                for app, _ in apps
            ],
            "final": "direct",
        },
    }


def render(
    policy: Policy,
    targets: dict,
    credentials: dict,
    *,
    auth_upstream: str = "http://api:8000",
) -> dict[str, str]:
    return {
        "caddy": caddy_config(policy, targets, auth_upstream=auth_upstream),
        "mihomo": json.dumps(mihomo_config(policy, credentials), indent=2) + "\n",
        "singbox": json.dumps(singbox_config(policy, credentials), indent=2) + "\n",
    }
