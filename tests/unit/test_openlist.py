import json

import httpx2
import pytest

from nexus_server.adapters.openlist import OpenListAdapter
from nexus_server.problem import ApiProblem

BASE = "https://openlist.example"


def test_all_storage_pages_and_nested_config_secrets():
    def respond(request):
        if request.url.path == "/api/public/settings":
            data = {
                "public": [{"oauth": {"token": "hidden-api"}}],
                "site_title": "Example",
            }
        else:
            page = int(request.url.params["page"])
            entry = {
                "id": page,
                "mount_path": f"/disk-{page}",
                "driver": "Local",
                "status": "work",
                "addition": json.dumps(
                    {"accounts": [{"password": "hidden-driver", "path": "/music"}]}
                ),
            }
            data = {"content": [entry], "total": 2}
        return httpx2.Response(200, json={"code": 200, "data": data})

    with httpx2.Client(transport=httpx2.MockTransport(respond)) as client:
        adapter = OpenListAdapter(client, frozenset({BASE}))
        assert [s.id for s in adapter.list_storages(BASE, "token")] == [1, 2]
        snapshot = adapter.export_sanitized_config(BASE, "token")
        assert len(snapshot["storages"]) == 2
        assert "hidden-" not in json.dumps(snapshot)
        assert "/music" in json.dumps(snapshot)
        assert snapshot["public_settings"]["site_title"] == "Example"


@pytest.mark.parametrize(
    "payload",
    [
        {"code": 401, "message": "hidden-credential"},
        {"code": 500, "message": "hidden-path"},
        {"code": 200, "data": {"content": [{"id": "bad"}]}},
        {"code": 200, "data": {"content": "malformed"}},
        {"code": 200, "data": {"content": [], "total": 1}},
        {},
    ],
)
def test_invalid_or_rejected_storage_response_is_a_safe_gateway_error(payload):
    with httpx2.Client(
        transport=httpx2.MockTransport(lambda _: httpx2.Response(200, json=payload))
    ) as client:
        adapter = OpenListAdapter(client, frozenset({BASE}))
        with pytest.raises(ApiProblem) as error:
            adapter.list_storages(BASE, "token")
        assert error.value.status == 502
        assert "hidden-" not in error.value.message


def test_task_server_failures_are_not_an_empty_task_list():
    with httpx2.Client(
        transport=httpx2.MockTransport(lambda _: httpx2.Response(503))
    ) as client:
        adapter = OpenListAdapter(client, frozenset({BASE}))
        with pytest.raises(ApiProblem) as error:
            adapter.list_tasks(BASE, "token", "copy")
        assert error.value.status == 502
