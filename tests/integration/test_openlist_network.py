import pytest
from pydantic import ValidationError

from nexus_server.network_policy import (
    APPS,
    IngressRule,
    Policy,
    ProxyGroup,
    ProxyNode,
    Target,
    caddy_config,
    mihomo_config,
    validate,
)


def test_openlist_egress_assignment_generates_mihomo_listener():
    assert APPS["openlist"] == ("mihomo", 17893)
    node = ProxyNode(name="hk", protocol="http", host="10.0.0.2", port=7890)
    group = ProxyGroup(name="cloud-drives", members=["direct", "hk"], selected="hk")
    policy = Policy(
        nodes=[node],
        groups=[group],
        assignments={"openlist": "cloud-drives", "comfyui": "direct"},
    )
    validate(policy, {}, [node], {})
    rendered = mihomo_config(policy, {})
    listeners = {item["name"]: item for item in rendered["listeners"]}
    assert listeners["openlist"]["port"] == 17893
    assert listeners["openlist"]["proxy"] == "cloud-drives"
    assert listeners["comfyui"]["proxy"] == "DIRECT"


def test_caddy_config_webdav_auth_bypass_and_streaming():
    targets = {
        "openlist": Target(
            name="OpenList",
            url="http://openlist:5244",
            health_path="/ping",
        )
    }
    policy = Policy(
        routes=[
            IngressRule(
                domain="files.nexus.localhost",
                target="openlist",
                tls="internal",
                allow=["192.168.1.0/24"],
                auth_required=True,
                auth_roles=["administrator"],
                auth_bypass_paths=["/dav/*", "/d/*", "/p/*"],
                stream_proxy=True,
            )
        ]
    )
    validate(policy, targets, [], {})
    rendered = caddy_config(policy, targets)
    assert "@permitted0 remote_ip 192.168.1.0/24" in rendered
    assert "@bypass0 path /dav /dav/* /d /d/* /p /p/*" in rendered
    assert "handle @permitted0 {" in rendered
    assert "handle @bypass0 {" in rendered
    assert "header_up X-Forwarded-Host {http.request.hostport}" in rendered
    for header in ("X-Nexus-User", "X-Nexus-Role"):
        assert rendered.index(f"request_header -{header}") < rendered.index(
            "handle @bypass0 {"
        )
    assert rendered.count("header_up Cookie") == 2
    assert rendered.count("nexus_portal_session") == 2
    assert "forward_auth http://api:8000 {" in rendered
    assert "flush_interval -1" in rendered
    # Ensure bypass sits inside the IP allowlist guard rather than outside it.
    assert rendered.index("handle @permitted0 {") < rendered.index("handle @bypass0 {")


@pytest.mark.parametrize(
    "bad_path",
    [
        "/",
        "/*",
        "/**",
        "/./*",
        "/*/files",
        "/dav/**",
        "/__nexus_auth",
        "/__Nexus_auth/*",
        "/__nexus_auth/login",
        "/dav/../etc",
        "dav/*",
    ],
)
def test_ingress_rule_rejects_unsafe_bypass_paths(bad_path: str):
    with pytest.raises(ValidationError):
        IngressRule(
            domain="files.nexus.localhost",
            target="openlist",
            auth_required=True,
            auth_bypass_paths=[bad_path],
        )
