from pathlib import Path

import pytest
from httpx2 import Client, MockTransport, Response
from yaml import safe_load

from nexus_server.adapters.deployment_engine import DeploymentEngine
from nexus_server.adapters.docker import DockerAdapter
from nexus_server.adapters.external import HttpProbe
from nexus_server.catalog import DeployInput, load_catalog, make_plan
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
    assert len(catalog) == 10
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
