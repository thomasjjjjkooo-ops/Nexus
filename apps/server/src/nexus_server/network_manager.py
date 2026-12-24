import json
import os
from contextlib import suppress
from difflib import unified_diff
from pathlib import Path
from threading import Lock

from pydantic import Field, TypeAdapter, ValidationError
from sqlalchemy.orm import Session

from nexus_server.adapters.network_services import NetworkServices, atomic_config
from nexus_server.applications import audit_event
from nexus_server.db import NetworkConfiguration
from nexus_server.network import WebURL
from nexus_server.network_policy import (
    APPS,
    ENGINES,
    Label,
    Policy,
    ProxyEndpoint,
    StrictModel,
    Target,
    render,
    validate,
)
from nexus_server.problem import ApiProblem


class ProxyCredential(StrictModel):
    username: str = Field(min_length=1, max_length=256)
    password: str = Field(min_length=1, max_length=1024)


class NetworkSettings:
    def __init__(self):
        self.project = os.environ.get("NEXUS_NETWORK_PROJECT", "")
        self.targets = {}
        self.endpoints = []
        self.credentials = {}
        self.probe = None
        self.auth_upstream = "http://api:8000"
        raw_auth_upstream = os.environ.get("NEXUS_AUTH_PORTAL_UPSTREAM")
        if raw_auth_upstream:
            try:
                self.auth_upstream = str(
                    TypeAdapter(WebURL).validate_python(raw_auth_upstream)
                ).rstrip("/")
            except ValidationError:
                raise ValueError(
                    "The network deployment settings could not be loaded."
                ) from None
        if not self.project:
            return
        try:
            self.targets = TypeAdapter(dict[Label, Target]).validate_json(
                os.environ.get("NEXUS_NETWORK_TARGETS", "{}")
            )
            self.endpoints = TypeAdapter(list[ProxyEndpoint]).validate_json(
                os.environ.get("NEXUS_NETWORK_PROXY_ENDPOINTS", "[]")
            )
            path = os.environ.get("NEXUS_NETWORK_CREDENTIALS_FILE")
            if path:
                entries = TypeAdapter(dict[Label, ProxyCredential]).validate_json(
                    Path(path).read_bytes()
                )
                self.credentials = {
                    key: entry.model_dump() for key, entry in entries.items()
                }
            probe = os.environ.get("NEXUS_NETWORK_PROBE")
            if probe:
                self.probe = TypeAdapter(WebURL).validate_python(probe)
        except (ValidationError, ValueError, OSError):
            raise ValueError(
                "The network deployment settings could not be loaded."
            ) from None


class NetworkManager:
    def __init__(self, engine, settings: NetworkSettings, services: NetworkServices):
        self.engine = engine
        self.settings = settings
        self.services = services
        self.lock = Lock()

    @property
    def enabled(self):
        return bool(self.settings.project and self.services.runtime.socket)

    def policy(self, record):
        return Policy.model_validate(record.policy)

    def snapshot(self):
        with Session(self.engine) as db:
            row = db.get_one(NetworkConfiguration, 1)
            return row.revision, self.policy(row), row.pending, row.result

    def check_policy(self, policy):
        validate(
            policy,
            self.settings.targets,
            self.settings.endpoints,
            self.settings.credentials,
        )

    def compile(self, policy):
        return render(
            policy,
            self.settings.targets,
            self.settings.credentials,
            auth_upstream=self.settings.auth_upstream,
        )

    def initialize(self):
        if not self.enabled:
            return
        revision, policy, pending, _ = self.snapshot()
        if pending:
            self.recover(policy, revision)
            return
        self.check_policy(policy)
        configs = self.compile(policy)
        for kind, contents in configs.items():
            path = self.services.path(kind)
            path.parent.mkdir(parents=True, exist_ok=True)
            if not path.exists():
                atomic_config(path, contents)
        self.clear_backups()

    def clear_backups(self):
        for kind in ENGINES:
            with suppress(OSError):
                self.services.path(kind, "previous").unlink(missing_ok=True)

    def recover(self, policy, revision, actor=None):
        contents = {}
        for kind in ENGINES:
            backup = self.services.path(kind, "previous")
            if backup.exists():
                contents[kind] = backup.read_text(encoding="utf-8")
                atomic_config(self.services.path(kind), contents[kind])
        for kind, config in contents.items():
            identity = self.services.container(kind, optional=True)
            if identity:
                self.services.activate(kind, identity)
                self.services.reach(kind, config)
        self.record(revision, policy, pending=False, result="rolled_back", actor=actor)
        self.clear_backups()

    def check_revision(self, revision, current, pending):
        if not self.enabled:
            raise ApiProblem(
                503,
                "network_disabled",
                "Enable the network Compose configuration and Docker access.",
            )
        if revision != current:
            raise ApiProblem(
                409,
                "network_revision_conflict",
                "This configuration changed. Reload the current policy.",
            )
        if pending:
            raise ApiProblem(
                409,
                "network_recovery_pending",
                "Recovery is pending. Restore the last effective configuration first.",
            )

    def plan(self, revision, policy):
        self.check_policy(policy)
        if any(not self.services.path(kind).exists() for kind in ENGINES):
            try:
                self.initialize()
            except OSError as error:
                raise ApiProblem(
                    503,
                    "network_uninitialized",
                    "Network configuration files could not be initialized. Check volume permissions and retry.",
                ) from error
        try:
            before = {
                kind: self.services.path(kind).read_text(encoding="utf-8")
                for kind in ENGINES
            }
        except OSError as error:
            raise ApiProblem(
                503,
                "network_uninitialized",
                "Active network configuration files are unavailable. Check volume permissions and retry.",
            ) from error
        live = self.compile(policy)
        changed = {
            kind: candidate
            for kind, candidate in live.items()
            if candidate != before[kind]
        }
        previews = [
            {
                "engine": kind,
                "text": "".join(
                    unified_diff(
                        redact(kind, before[kind]).splitlines(keepends=True),
                        redact(kind, live[kind]).splitlines(keepends=True),
                        fromfile=f"{kind}@{revision}",
                        tofile=f"{kind}@candidate",
                    )
                ),
            }
            for kind in ENGINES
        ]
        self.services.validate(changed)
        return changed, previews

    def preview(self, revision, policy):
        with self.lock:
            current, _, pending, _ = self.snapshot()
            self.check_revision(revision, current, pending)
            return self.plan(revision, policy)[1]

    def record(self, revision, policy, *, pending, result, actor=None):
        with Session(self.engine) as db:
            row = db.get_one(NetworkConfiguration, 1)
            row.revision = revision
            row.policy = policy.model_dump(mode="json")
            row.pending = pending
            row.result = result
            if actor:
                db.add(audit_event(actor, "network.apply", str(revision), result))
            db.commit()

    def apply(self, revision, policy, actor):
        with self.lock:
            current, previous, pending, _ = self.snapshot()
            self.check_revision(revision, current, pending)
            changed, _ = self.plan(revision, policy)
            self.clear_backups()
            for kind in changed:
                atomic_config(
                    self.services.path(kind, "previous"),
                    self.services.path(kind).read_text(encoding="utf-8"),
                )
            self.record(revision, previous, pending=True, result="applying")
            try:
                for kind, contents in changed.items():
                    atomic_config(self.services.path(kind), contents)
                    self.services.activate(kind)
                    self.services.reach(kind, contents)
                if "caddy" in changed:
                    for key in {rule.target for rule in policy.routes}:
                        self.services.upstream(self.settings.targets[key])
                if self.settings.probe:
                    for app, (kind, _) in APPS.items():
                        if kind in changed:
                            self.services.egress(app, self.settings.probe)
                self.record(
                    revision + 1, policy, pending=False, result="applied", actor=actor
                )
                self.clear_backups()
            except Exception as error:
                try:
                    self.recover(previous, revision, actor)
                except Exception:
                    raise ApiProblem(
                        503,
                        "network_recovery_failed",
                        "The apply failed and recovery is pending. Retry recovery once the engine is available.",
                    ) from error
                detail = (
                    error.message
                    if isinstance(error, ApiProblem)
                    else "The configuration could not be applied."
                )
                raise ApiProblem(
                    502,
                    "network_rolled_back",
                    detail + " The previous configuration was restored.",
                ) from error


def redact(kind: str, contents: str) -> str:
    if kind == "caddy":
        return contents
    config = json.loads(contents)
    for node in config["proxies" if kind == "mihomo" else "outbounds"]:
        for field in ("username", "password"):
            if field in node:
                node[field] = "[redacted]"
    return json.dumps(config, indent=2) + "\n"
