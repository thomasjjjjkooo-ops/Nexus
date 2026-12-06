import json

import pytest

from nexus_server.network_manager import redact
from nexus_server.network_policy import Policy, ProxyEndpoint, Target, render, validate
from nexus_server.problem import ApiProblem


def test_specific_ingress_paths_precede_fallback_and_acl_precedes_denial():
    target = Target(name="Example", url="http://example:8000")
    policy = Policy.model_validate(
        {
            "routes": [
                {"domain": "APP.EXAMPLE.", "target": "example", "tls": "http"},
                {
                    "domain": "app.example",
                    "target": "example",
                    "path": "/admin/",
                    "tls": "http",
                    "allow": ["192.0.2.0/24"],
                },
            ]
        }
    )
    validate(policy, {"example": target}, [], {})
    caddy = render(policy, {"example": target}, {})["caddy"]
    assert "@route0 path /admin /admin/*" in caddy
    assert caddy.index("handle @route0") < caddy.index("handle {")
    assert caddy.index("reverse_proxy @permitted0") < caddy.index("respond 403")
    policy.routes.append(policy.routes[0])
    with pytest.raises(ApiProblem, match="Duplicate route"):
        validate(policy, {"example": target}, [], {})


def test_group_selection_and_redaction_use_engine_native_layout():
    policy = Policy.model_validate(
        {
            "nodes": [
                {
                    "name": "node",
                    "protocol": "socks5",
                    "host": "proxy.example",
                    "port": 1080,
                    "credential": "example-secret",
                }
            ],
            "groups": [
                {"name": "group", "selected": "node", "members": ["direct", "node"]}
            ],
            "assignments": {"comfyui": "group", "code-server": "group"},
        }
    )
    credentials = {
        "example-secret": {"username": "fixture-user", "password": "fixture-value"}
    }
    with pytest.raises(ApiProblem, match="outside the proxy allowlist"):
        validate(policy, {}, [], credentials)
    validate(policy, {}, [ProxyEndpoint(host="proxy.example", port=1080)], credentials)
    configs = render(policy, {}, credentials)
    assert json.loads(configs["mihomo"])["proxy-groups"][0]["proxies"] == [
        "node",
        "DIRECT",
    ]
    assert json.loads(configs["singbox"])["outbounds"][-1]["default"] == "node"
    for engine in ("mihomo", "singbox"):
        assert "[redacted]" in redact(engine, configs[engine])
        assert "fixture-value" not in redact(engine, configs[engine])


def test_ingress_forward_auth_renders_portal_and_blocks_reserved_path():
    target = Target(name="ComfyUI", url="http://comfyui:8188")
    policy = Policy.model_validate(
        {
            "routes": [
                {
                    "domain": "comfy.nexus.test",
                    "target": "comfyui",
                    "tls": "internal",
                    "allow": ["192.0.2.0/24"],
                    "auth_required": True,
                    "auth_roles": ["administrator", "developer", "developer"],
                }
            ]
        }
    )
    validate(policy, {"comfyui": target}, [], {})
    caddy = render(
        policy,
        {"comfyui": target},
        {},
        auth_upstream="http://api:8000",
    )["caddy"]
    assert "handle /__nexus_auth/*" in caddy
    assert "header_up Host api" in caddy
    assert "request_header -X-Nexus-User" in caddy
    assert "request_header -X-Nexus-Role" in caddy
    assert "forward_auth http://api:8000" in caddy
    assert "uri /__nexus_auth/verify?app=comfyui&roles=administrator,developer" in caddy
    auth = caddy.split("forward_auth http://api:8000", 1)[1].split("}", 1)[0]
    assert "header_up -Connection" in auth
    assert "header_up -Upgrade" in auth
    assert "copy_headers X-Nexus-User X-Nexus-Role" in caddy
    assert caddy.index("handle /__nexus_auth/*") < caddy.index("handle @permitted0")
    assert caddy.index("forward_auth http://api:8000") < caddy.index(
        "reverse_proxy http://comfyui:8188"
    )
    assert caddy.index("handle @permitted0") < caddy.index("respond 403")

    reserved = Policy.model_validate(
        {
            "routes": [
                {
                    "domain": "comfy.nexus.test",
                    "target": "comfyui",
                    "path": "/__nexus_auth",
                    "tls": "http",
                }
            ]
        }
    )
    with pytest.raises(ApiProblem, match="__nexus_auth"):
        validate(reserved, {"comfyui": target}, [], {})
