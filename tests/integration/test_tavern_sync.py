import json
from pathlib import Path

from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from httpx2 import Client, MockTransport, Response
from sqlalchemy.orm import Session

from nexus_server.admin import PASSWORD_HASHER, create_admin
from nexus_server.config import Settings
from nexus_server.db import User, build_engine
from nexus_server.main import create_app

API = "/api/v1"
SYNC = API + "/tavern-sync"
WRITE = {"X-Nexus-Request": "1"}
HUB = "AAAAAAA-AAAAAAA-AAAAAAA-AAAAAAA-AAAAAAA-AAAAAAA-AAAAAAA-AAAAAAA"
PEER = "BBBBBBB-BBBBBBB-BBBBBBB-BBBBBBB-BBBBBBB-BBBBBBB-BBBBBBB-BBBBBBB"
ADMIN = {"username": "sync-admin", "password": "sync-test-admin-password"}
VIEWER = {"username": "sync-viewer", "password": "sync-test-viewer-password"}


def test_tavern_sync_access_and_configuration(tmp_path, monkeypatch):
    database_url = f"sqlite:///{(tmp_path / 'nexus.db').as_posix()}"
    monkeypatch.setenv("NEXUS_DATABASE_URL", database_url)
    command.upgrade(
        Config(str(Path(__file__).resolve().parents[2] / "apps/server/alembic.ini")),
        "head",
    )
    engine = build_engine(database_url)
    try:
        create_admin(engine, ADMIN["username"], ADMIN["password"])
        with Session(engine) as db:
            db.add(
                User(
                    username=VIEWER["username"],
                    password_hash=PASSWORD_HASHER.hash(VIEWER["password"]),
                    role="viewer",
                )
            )
            db.commit()
    finally:
        engine.dispose()

    config = {"folders": [], "devices": [{"deviceID": HUB}], "options": {}}
    config_updates = []
    scans = []

    def handler(request):
        nonlocal config
        path = request.url.path
        if path == "/rest/config" and request.method == "PUT":
            config = json.loads(request.content)
            config_updates.append(config)
            return Response(200)
        if path == f"/rest/config/devices/{PEER}" and request.method == "PATCH":
            config["devices"][1].update(json.loads(request.content))
            return Response(200)
        if path == "/rest/db/scan" and request.method == "POST":
            scans.append(request.url.params["folder"])
            return Response(200)
        replies = {
            "/rest/system/status": {"myID": HUB},
            "/rest/config": config,
            "/rest/system/connections": {"connections": {PEER: {"connected": True}}},
            "/rest/svc/deviceid": {"id": request.url.params.get("id")},
            "/rest/config/defaults/device": {"autoAcceptFolders": True},
            "/rest/config/defaults/folder": {"devices": [], "type": "receiveonly"},
            "/rest/db/status": {
                "state": "syncing",
                "needTotalItems": 2,
                "pullErrors": 1,
            },
        }
        assert request.method == "GET" and path in replies
        return Response(200, json=replies[path])

    app = create_app(Settings(database_url=database_url, monitor_interval_seconds=0))
    with (
        TestClient(app, base_url="http://127.0.0.1") as client,
        Client(
            base_url="http://localhost", transport=MockTransport(handler)
        ) as syncthing,
    ):
        payload = {
            "device_id": PEER,
            "name": "Laptop",
            "datasets": ["st-chats", "st-worlds"],
        }
        assert client.get(SYNC).status_code == 401
        assert (
            client.post(API + "/auth/login", json=VIEWER, headers=WRITE).status_code
            == 200
        )
        assert client.get(SYNC).status_code == 403
        assert (
            client.post(SYNC + "/devices", json=payload, headers=WRITE).status_code
            == 403
        )
        assert (
            client.post(API + "/auth/login", json=ADMIN, headers=WRITE).status_code
            == 200
        )
        assert client.get(SYNC).json()["configured"] is False
        app.state.tavern_sync.hub.client = syncthing
        assert client.post(SYNC + "/devices", json=payload).status_code == 403
        for invalid in (
            payload | {"datasets": ["secrets.json"]},
            payload | {"datasets": ["st-chats", "st-chats"]},
            payload | {"device_id": HUB},
            payload | {"path": "/elsewhere"},
        ):
            assert (
                client.post(SYNC + "/devices", json=invalid, headers=WRITE).status_code
                == 422
            )
        assert not config_updates

        for _ in range(2):
            assert (
                client.post(SYNC + "/devices", json=payload, headers=WRITE).status_code
                == 204
            )
        assert len(config_updates) == 1
        peers = config["folders"][0]["devices"]
        config["folders"][0]["devices"] = None
        assert client.get(SYNC).status_code == 409
        assert (
            client.post(SYNC + "/devices", json=payload, headers=WRITE).status_code
            == 409
        )
        assert len(config_updates) == 1
        config["folders"][0]["devices"] = peers
        assert {folder["path"] for folder in config["folders"]} == {
            "/var/syncthing/Sync/chats",
            "/var/syncthing/Sync/worlds",
        }
        assert all(
            folder["versioning"]["type"] == "staggered" for folder in config["folders"]
        )
        assert config["devices"][1]["autoAcceptFolders"] is False
        assert config["options"]["globalAnnounceEnabled"] is False

        response = client.get(SYNC).json()
        assert response["hub_id"] == HUB
        assert response["devices"][0]["connected"] is True
        chats = next(
            folder for folder in response["datasets"] if folder["id"] == "st-chats"
        )
        assert (chats["state"], chats["pending_items"], chats["pull_errors"]) == (
            "syncing",
            2,
            1,
        )
        assert (
            client.put(
                SYNC + f"/devices/{PEER}", json={"paused": True}, headers=WRITE
            ).status_code
            == 204
        )
        assert client.get(SYNC).json()["devices"][0]["paused"] is True
        assert (
            client.post(SYNC + "/datasets/st-worlds/scan", headers=WRITE).status_code
            == 204
        )
        assert scans == ["st-worlds"]

        config["folders"][0]["path"] = "/different-root/chats"
        assert (
            client.delete(SYNC + f"/devices/{PEER}", headers=WRITE).status_code == 409
        )
        assert len(config_updates) == 1
        config["folders"][0]["path"] = "/var/syncthing/Sync/chats"
        assert (
            client.delete(SYNC + f"/devices/{PEER}", headers=WRITE).status_code == 204
        )
        assert client.get(SYNC).json()["devices"] == []
        assert len(config["folders"]) == 2
        assert all(
            folder["devices"] == [{"deviceID": HUB}] for folder in config["folders"]
        )
        audit = client.get(API + "/audit/search?action_prefix=tavern_sync.").json()
        assert {item["action"] for item in audit["items"]} == {
            "tavern_sync.pair",
            "tavern_sync.pause",
            "tavern_sync.remove",
            "tavern_sync.scan",
        }
