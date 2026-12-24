from pathlib import Path

import pytest
from httpx2 import Client, MockTransport, Response
from yaml import safe_load

from nexus_server.adapters.deployment_engine import (
    DeploymentEngine,
    _format_dotenv_value,
)
from nexus_server.adapters.docker import DockerAdapter
from nexus_server.adapters.external import HttpProbe
from nexus_server.catalog import (
    DeployInput,
    load_catalog,
    make_plan,
    parse_custom_template,
)
from nexus_server.problem import ApiProblem

CATALOG = Path(__file__).resolve().parents[2] / "catalog/templates"


def test_port_conflicts_allow_null_docker_ports():
    def respond(request):
        assert request.url.path == "/containers/json"
        return Response(
            200,
            json=[
                {"Id": "internal", "Ports": None},
                {"Id": "external", "Ports": [{"Type": "tcp", "PublicPort": 8080}]},
            ],
        )

    with Client(base_url="http://docker", transport=MockTransport(respond)) as http:
        docker = DockerAdapter(http, HttpProbe(http, frozenset()))
        engine = DeploymentEngine(docker, None, "host")
        assert engine.conflicts({8080}) == {8080}
        assert engine.conflicts({8080}, previous_id="internal") == {8080}


def test_all_templates_render_pinned_loopback_compose_specs():
    catalog = load_catalog(CATALOG)
    assert len(catalog) == 16
    assert {"vllm", "n8n", "qdrant", "speaches", "kokoro-tts", "searxng"} <= set(
        catalog
    )
    for template in catalog.values():
        for version in template.versions:
            value = DeployInput(
                template_id=template.id,
                name=template.name,
                version=version.version,
                ports={entry.key: entry.default for entry in template.ports},
            )
            plan = make_plan(template, value, "preview", "nexusapp-preview")
            document = safe_load(plan.compose_yaml)
            service = document["services"]["app"]
            assert "@sha256:" in service["image"] and all(
                count > 0 for count in version.download_bytes.values()
            )
            assert all(port["host_ip"] == "127.0.0.1" for port in service["ports"])
            assert service["labels"]["io.nexus.managed"] == "true"
            assert all(
                volume["external"] for volume in document.get("volumes", {}).values()
            )
            assert all(mount["type"] == "volume" for mount in service["volumes"])
            for mount in service["volumes"]:
                if mount["source"] in plan.volume_owners:
                    assert mount["volume"]["nocopy"] is True


def test_caddy_plan_requires_declared_version_ports_and_environment():
    template = load_catalog(CATALOG)["caddy"]
    payload = DeployInput(
        template_id="caddy", name="Files", version="2.11.2", ports={"http": 8086}
    )
    for patch, code in [
        ({"version": "latest"}, "version_unavailable"),
        ({"ports": {"other": 8086}}, "invalid_ports"),
        ({"environment": {"NEXUS_LOG_LEVEL": "${SECRET}"}}, "invalid_environment"),
        ({"environment": {"API_KEY": "not-used"}}, "invalid_environment"),
    ]:
        with pytest.raises(ApiProblem) as raised:
            make_plan(
                template,
                payload.model_copy(update=patch),
                "preview",
                "nexusapp-preview",
            )
        assert raised.value.code == code


def test_compose_keeps_template_values_literal(tmp_path):
    template = load_catalog(CATALOG)["openlist"]
    directory = tmp_path / "$MEDIA"
    directory.mkdir()
    template.runtime.entrypoint = ["$ENTRY"]
    template.versions[0].command = ["$COMMAND"]
    template.runtime.configs = {"/etc/$FILE": "$CONFIG"}
    template.healthcheck.command = ["$CHECK"]
    plan = make_plan(
        template,
        DeployInput(
            template_id="openlist",
            name="Files",
            version=template.versions[0].version,
            ports={"http": 8086},
            host_binds=[{"source": str(directory), "target_name": "media"}],
        ),
        "preview",
        "nexusapp-preview",
        allowed_bind_roots=(tmp_path,),
    )
    service = safe_load(plan.compose_yaml)["services"]["app"]
    assert service["entrypoint"] == ["$$ENTRY"]
    assert service["command"] == ["$$COMMAND"]
    assert service["configs"][0]["target"] == "/etc/$$FILE"
    assert service["healthcheck"]["test"] == ["CMD", "$$CHECK"]
    assert service["volumes"][-1]["source"].endswith("$$MEDIA")
    assert plan.host_binds[0].source == str(directory.resolve())


def test_secret_environment_binding_and_custom_yaml_security():
    qdrant = load_catalog(CATALOG)["qdrant"]
    entry_id = "11111111-2222-3333-4444-555555555555"
    plan = make_plan(
        qdrant,
        DeployInput(
            template_id="qdrant",
            name="Vector DB",
            version=qdrant.versions[0].version,
            ports={"http": 16333, "grpc": 16334},
            environment={"QDRANT__SERVICE__API_KEY": f"secret:{entry_id}"},
        ),
        "preview",
        "nexusapp-preview",
    )
    assert plan.secret_bindings == {"QDRANT__SERVICE__API_KEY": entry_id}
    assert "${NEXUS_SECRET_QDRANT__SERVICE__API_KEY}" in plan.compose_yaml
    assert entry_id not in plan.compose_yaml

    # Plaintext values are rejected for secret environment keys.
    with pytest.raises(ApiProblem) as raised:
        make_plan(
            qdrant,
            DeployInput(
                template_id="qdrant",
                name="Vector DB",
                version=qdrant.versions[0].version,
                ports={"http": 16333, "grpc": 16334},
                environment={"QDRANT__SERVICE__API_KEY": "raw-plaintext-value"},
            ),
            "preview",
            "nexusapp-preview",
        )
    assert raised.value.code == "invalid_environment"

    assert _format_dotenv_value("a$b") == "'a$b'"
    assert _format_dotenv_value("a'b$c") == '"a\'b$$c"'
    assert _format_dotenv_value("abc\\") == '"abc\\\\"'
    assert _format_dotenv_value("a\r\nb") == '"a\\r\\nb"'

    valid_yaml = """
id: custom-app
name: Custom App
category: ai
source: https://example.com/custom
versions:
  - version: "1.0.0"
    image: ghcr.io/example/app:1.0.0@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef
    download_bytes: { amd64: 1024 }
ports: [{ key: http, container: 8080, default: 18088 }]
volumes: [{ key: data, path: /data }]
healthcheck: { type: process }
requirements: { cpu_cores: 1, memory_mib: 128 }
"""
    parsed = parse_custom_template(valid_yaml, {"caddy"})
    assert parsed.custom is True
    assert parsed.id == "custom-app"

    # Rejects colliding built-in id, unpinned image, docker.sock mount, and unknown Compose keys.
    with pytest.raises(ApiProblem) as collision:
        parse_custom_template(valid_yaml.replace("custom-app", "caddy"), {"caddy"})
    assert collision.value.code == "template_id_conflict"

    with pytest.raises(ApiProblem) as docker_sock:
        parse_custom_template(
            valid_yaml.replace("/data", "/var/run/docker.sock"), {"caddy"}
        )
    assert docker_sock.value.code == "unsafe_template"

    with pytest.raises(ApiProblem) as unpinned:
        parse_custom_template(
            valid_yaml.replace(
                "@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
                "",
            ),
            {"caddy"},
        )
    assert unpinned.value.code == "invalid_template_schema"

    with pytest.raises(ApiProblem) as privileged:
        parse_custom_template(valid_yaml + "privileged: true\n", {"caddy"})
    assert privileged.value.code == "invalid_template_schema"
