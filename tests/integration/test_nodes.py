import base64
import hashlib
import json
import secrets
from dataclasses import replace
from pathlib import Path
from time import time

import pytest
from alembic import command
from alembic.config import Config
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.orm import Session
from test_control_plane import API, WRITE, initialize, login

from nexus_server.agent_gateway import ROOT, create_gateway
from nexus_server.config import Settings
from nexus_server.db import NodeInvitation, RemoteNode
from nexus_server.main import create_app

ID = "a" * 64
BODY = {
    "report": {
        "hostname": "fixture",
        "os": "linux",
        "arch": "arm64",
        "version": "0.1",
        "scope": "container",
        "resources": {"cpu_count": 2, "memory_total": 4096},
        "capabilities": ["inventory", "logs", "lifecycle"],
        "containers": [
            {"id": ID, "name": "fixture", "image": "fixture:1", "state": "running"}
        ],
    }
}


@pytest.fixture
def settings(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'nexus.db'}"
    monkeypatch.setenv("NEXUS_DATABASE_URL", url)
    config = Path(__file__).resolve().parents[2] / "apps/server/alembic.ini"
    command.upgrade(Config(str(config)), "head")
    return Settings(database_url=url)


def url64(source: bytes):
    return base64.urlsafe_b64encode(source).rstrip(b"=").decode()


class Identity:
    def __init__(self):
        self.private = Ed25519PrivateKey.generate()
        public = self.private.public_key().public_bytes_raw()
        self.public = url64(public)
        self.id = hashlib.sha256(public).hexdigest()

    def enrollment(self, token):
        return {
            "invitation": token,
            "public_key": self.public,
            "proof": url64(
                self.private.sign(f"NEXUS-ENROLL-1\n{token}\n{self.public}".encode())
            ),
        }

    def signed(self, content=None, stamp=None):
        raw = json.dumps(content or BODY).encode()
        stamp = str(stamp if stamp is not None else int(time()))
        nonce = secrets.token_urlsafe(16)
        message = "\n".join(
            (
                "NEXUS-AGENT-1",
                "POST",
                ROOT + "/heartbeat",
                self.id,
                stamp,
                nonce,
                hashlib.sha256(raw).hexdigest(),
            )
        )
        return {
            "content": raw,
            "headers": {
                "X-Nexus-Node": self.id,
                "X-Nexus-Timestamp": stamp,
                "X-Nexus-Nonce": nonce,
                "X-Nexus-Signature": url64(self.private.sign(message.encode())),
            },
        }


def test_enrollment_is_one_time_and_heartbeat_requires_tls_and_fresh_signature(
    settings,
):
    settings = replace(settings, nodes_enabled=True)
    initialize(settings)
    admin = create_app(settings)
    agent = create_gateway(settings)
    identity = Identity()
    with (
        TestClient(admin, base_url="http://127.0.0.1") as console,
        TestClient(agent, base_url="https://127.0.0.1") as gateway,
    ):
        assert console.get(API + "/nodes").status_code == 401
        login(console)
        payload = {"name": "Linux fixture", "grants": ["inventory", "logs"]}
        assert console.post(API + "/nodes/invitations", json=payload).status_code == 403
        issued = console.post(API + "/nodes/invitations", json=payload, headers=WRITE)
        assert issued.status_code == 201
        token = issued.json()["token"]
        assert token not in console.get(API + "/nodes/invitations").text
        with Session(admin.state.engine) as db:
            assert (
                db.get(NodeInvitation, issued.json()["id"]).token_hash
                == hashlib.sha256(token.encode()).hexdigest()
            )
        assert (
            gateway.post(
                "http://127.0.0.1" + ROOT + "/enroll", json=identity.enrollment(token)
            ).status_code
            == 403
        )
        bad = {**identity.enrollment(token), "public_key": Identity().public}
        assert gateway.post(ROOT + "/enroll", json=bad).status_code == 401
        assert (
            gateway.post(ROOT + "/enroll", json=identity.enrollment(token)).status_code
            == 204
        )
        assert (
            gateway.post(
                ROOT + "/enroll", json=Identity().enrollment(token)
            ).status_code
            == 401
        )
        signed = identity.signed()
        assert gateway.post(ROOT + "/heartbeat", **signed).status_code == 200
        assert gateway.post(ROOT + "/heartbeat", **signed).status_code == 409
        assert (
            gateway.post(
                ROOT + "/heartbeat", **identity.signed(stamp=int(time()) - 61)
            ).status_code
            == 401
        )
        bad_body = identity.signed()
        bad_body["content"] += b" "
        assert gateway.post(ROOT + "/heartbeat", **bad_body).status_code == 401
        (metrics,) = console.get(API + "/nodes").json()["nodes"]
        assert (
            metrics["status"] == "online"
            and metrics["report"]["resources"]["cpu_count"] == 2
        )
        assert set(metrics["report"]["capabilities"]) == {"inventory", "logs"}
        assert (
            console.delete(API + "/nodes/" + identity.id, headers=WRITE).status_code
            == 204
        )
        assert gateway.post(ROOT + "/heartbeat", **identity.signed()).status_code == 401


def test_commands_are_scoped_and_dispatched_once_across_offline_recovery(settings):
    settings = replace(settings, nodes_enabled=True)
    initialize(settings)
    admin = create_app(settings)
    one, two = Identity(), Identity()
    with (
        TestClient(admin, base_url="http://127.0.0.1") as console,
        TestClient(create_gateway(settings), base_url="https://127.0.0.1") as gateway,
    ):
        login(console)
        root = API + "/nodes"
        for identity, grants in (
            (one, ["inventory", "logs", "lifecycle"]),
            (two, ["inventory", "logs"]),
        ):
            invite = console.post(
                root + "/invitations",
                json={"name": identity.id, "grants": grants},
                headers=WRITE,
            ).json()
            assert (
                gateway.post(
                    ROOT + "/enroll", json=identity.enrollment(invite["token"])
                ).status_code
                == 204
            )
            assert (
                gateway.post(ROOT + "/heartbeat", **identity.signed()).status_code
                == 200
            )

        path = root + "/" + one.id + "/operations"
        restart = {"action": "restart", "container_id": ID}
        assert (
            console.post(
                root + "/" + two.id + "/operations", json=restart, headers=WRITE
            ).status_code
            == 403
        )
        assert (
            console.post(
                path, json={**restart, "container_id": "b" * 64}, headers=WRITE
            ).status_code
            == 403
        )
        job = console.post(path, json=restart, headers=WRITE)
        assert job.status_code == 202
        job_id = job.json()["id"]
        assert console.post(path, json=restart, headers=WRITE).status_code == 409
        assert (
            gateway.post(ROOT + "/heartbeat", **two.signed()).json()["command"] is None
        )
        sent = gateway.post(ROOT + "/heartbeat", **one.signed()).json()
        assert sent["command"]["id"] == job_id
        assert (
            gateway.post(ROOT + "/heartbeat", **one.signed()).json()["command"] is None
        )
        claimed = {**BODY, "result": {"id": job_id}}
        gateway.post(ROOT + "/heartbeat", **two.signed(claimed))
        assert console.get(path + "/" + job_id).json()["state"] == "dispatched"
        assert (
            console.get(root + "/" + two.id + "/operations/" + job_id).status_code
            == 404
        )
        assert (
            gateway.post(ROOT + "/heartbeat", **one.signed(claimed)).json()[
                "acknowledged"
            ]
            == job_id
        )
        assert console.get(path + "/" + job_id).json()["state"] == "succeeded"

        with Session(admin.state.engine) as db:
            db.execute(
                update(RemoteNode)
                .where(RemoteNode.id == one.id)
                .values(last_seen=int(time()) - 30)
            )
            db.commit()
        offline = next(
            row for row in console.get(root).json()["nodes"] if row["id"] == one.id
        )
        assert (
            offline["status"] == "offline"
            and offline["report"]["resources"]["memory_total"] == 4096
        )
        assert console.post(path, json=restart, headers=WRITE).status_code == 409
        assert (
            gateway.post(ROOT + "/heartbeat", **one.signed()).json()["command"] is None
        )
        assert console.post(path, json=restart, headers=WRITE).status_code == 202


def test_remote_container_pause_unpause_and_node_maintenance_api(settings):
    settings = replace(settings, nodes_enabled=True)
    initialize(settings)
    admin = create_app(settings)
    node_id = Identity()
    with (
        TestClient(admin, base_url="http://127.0.0.1") as console,
        TestClient(create_gateway(settings), base_url="https://127.0.0.1") as gateway,
    ):
        login(console)
        root = API + "/nodes"
        invite = console.post(
            root + "/invitations",
            json={"name": "GPU Worker", "grants": ["inventory", "logs", "lifecycle"]},
            headers=WRITE,
        ).json()
        assert (
            gateway.post(
                ROOT + "/enroll", json=node_id.enrollment(invite["token"])
            ).status_code
            == 204
        )
        assert gateway.post(ROOT + "/heartbeat", **node_id.signed()).status_code == 200

        ops_path = f"{root}/{node_id.id}/operations"
        # Cannot unpause a running container.
        bad_unpause = console.post(
            ops_path, json={"action": "unpause", "container_id": ID}, headers=WRITE
        )
        assert bad_unpause.status_code == 409
        assert bad_unpause.json()["error"]["code"] == "container_state_invalid"

        # Pause a running container.
        pause_job = console.post(
            ops_path, json={"action": "pause", "container_id": ID}, headers=WRITE
        )
        assert pause_job.status_code == 202
        pause_id = pause_job.json()["id"]
        sent = gateway.post(ROOT + "/heartbeat", **node_id.signed()).json()
        assert sent["command"]["id"] == pause_id
        assert sent["command"]["action"] == "pause"

        paused_body = {
            "report": {
                **BODY["report"],
                "containers": [
                    {
                        "id": ID,
                        "name": "fixture",
                        "image": "fixture:1",
                        "state": "paused",
                    }
                ],
            },
            "result": {"id": pause_id},
        }
        ack = gateway.post(ROOT + "/heartbeat", **node_id.signed(paused_body)).json()
        assert ack["acknowledged"] == pause_id
        assert console.get(f"{ops_path}/{pause_id}").json()["state"] == "succeeded"

        # Cannot pause an already paused container.
        bad_pause = console.post(
            ops_path, json={"action": "pause", "container_id": ID}, headers=WRITE
        )
        assert bad_pause.status_code == 409
        assert bad_pause.json()["error"]["code"] == "container_state_invalid"

        # Resume the paused container.
        unpause_job = console.post(
            ops_path, json={"action": "unpause", "container_id": ID}, headers=WRITE
        )
        assert unpause_job.status_code == 202
        unpause_id = unpause_job.json()["id"]
        sent = gateway.post(
            ROOT + "/heartbeat", **node_id.signed({"report": paused_body["report"]})
        ).json()
        assert sent["command"]["id"] == unpause_id
        assert sent["command"]["action"] == "unpause"
        done = gateway.post(
            ROOT + "/heartbeat",
            **node_id.signed({**BODY, "result": {"id": unpause_id}}),
        ).json()
        assert done["acknowledged"] == unpause_id
        assert console.get(f"{ops_path}/{unpause_id}").json()["state"] == "succeeded"

        # Enter and exit maintenance mode while keeping heartbeats alive.
        maint_path = f"{root}/{node_id.id}/maintenance"
        entered = console.put(
            maint_path,
            json={"enabled": True, "reason": "Driver upgrade"},
            headers=WRITE,
        )
        assert entered.status_code == 200
        body = entered.json()
        assert body["node"]["maintenance"] is True
        assert body["node"]["maintenance_reason"] == "Driver upgrade"
        assert body["node"]["drain_state"] == "drained"
        assert body["canceled_jobs"] == 0 and body["queued_unloads"] == 0

        # Heartbeats still succeed during maintenance.
        assert gateway.post(ROOT + "/heartbeat", **node_id.signed()).status_code == 200

        exited = console.put(maint_path, json={"enabled": False}, headers=WRITE)
        assert exited.status_code == 200
        assert exited.json()["node"]["maintenance"] is False
        assert exited.json()["node"]["maintenance_reason"] is None
        assert exited.json()["node"]["drain_state"] == "idle"

        # Revoked nodes cannot enter maintenance mode.
        assert console.delete(f"{root}/{node_id.id}", headers=WRITE).status_code == 204
        rejected = console.put(maint_path, json={"enabled": True}, headers=WRITE)
        assert rejected.status_code == 409
        assert rejected.json()["error"]["code"] == "node_revoked"
