import os
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from nexus_server.network import WebURL
from nexus_server.network_policy import hostname

DEFAULT_ALLOWED_HOSTS = ("127.0.0.1", "localhost", "api")


def parse_allowed_hosts(raw: str) -> tuple[str, ...]:
    hosts = list(DEFAULT_ALLOWED_HOSTS)
    for entry in raw.split(","):
        value = entry.strip()
        if not value:
            continue
        normalized = hostname(value)
        if normalized not in hosts:
            hosts.append(normalized)
    return tuple(hosts)


def secret(name: str) -> str | None:
    path = os.environ.get(f"{name}_FILE")
    value = (
        Path(path).read_text(encoding="utf-8").strip() if path else os.environ.get(name)
    )
    return value or None


@dataclass(frozen=True)
class Settings:
    database_url: str = "sqlite:///./nexus.db"
    docker_socket: str | None = None
    health_targets: frozenset[str] = frozenset()
    secure_cookies: bool = False
    runtime_scope: str = "host"
    catalog_dir: Path = Path(__file__).resolve().parents[4] / "catalog" / "templates"
    ai_targets: frozenset[str] = frozenset()
    litellm_url: str | None = None
    litellm_key: str | None = field(default=None, repr=False)
    ai_encryption_key: str | None = field(default=None, repr=False)
    allowed_hosts: tuple[str, ...] = DEFAULT_ALLOWED_HOSTS
    nodes_enabled: bool = False

    @classmethod
    def from_env(cls) -> "Settings":
        targets = [
            target.strip()
            for target in os.environ.get("NEXUS_HEALTH_TARGETS", "").split(",")
            if target.strip()
        ]
        adapter = TypeAdapter(WebURL)
        try:
            allowed_targets = frozenset(
                str(adapter.validate_python(target)) for target in targets
            )
            ai_targets = frozenset(
                str(adapter.validate_python(target.strip())).rstrip("/")
                for target in os.environ.get("NEXUS_AI_ALLOWED_BASES", "").split(",")
                if target.strip()
            )
            litellm = os.environ.get("NEXUS_LITELLM_URL")
            litellm_url = (
                str(adapter.validate_python(litellm)).rstrip("/") if litellm else None
            )
        except ValidationError:
            raise ValueError(
                "Configured service URLs must be HTTP(S) URLs without credentials, query strings or fragments."
            ) from None
        try:
            allowed_hosts = parse_allowed_hosts(
                os.environ.get("NEXUS_ALLOWED_HOSTS", "")
            )
        except ValueError:
            raise ValueError(
                "NEXUS_ALLOWED_HOSTS entries must be valid hostnames or IP addresses without wildcards."
            ) from None
        return cls(
            database_url=os.environ.get("NEXUS_DATABASE_URL", cls.database_url),
            docker_socket=os.environ.get("NEXUS_DOCKER_SOCKET") or None,
            health_targets=allowed_targets,
            secure_cookies=os.environ.get("NEXUS_SECURE_COOKIES") == "1",
            runtime_scope=os.environ.get("NEXUS_RUNTIME_SCOPE", "host"),
            catalog_dir=Path(os.environ.get("NEXUS_CATALOG_DIR", str(cls.catalog_dir))),
            ai_targets=ai_targets,
            litellm_url=litellm_url,
            litellm_key=secret("NEXUS_LITELLM_KEY"),
            ai_encryption_key=secret("NEXUS_AI_ENCRYPTION_KEY"),
            allowed_hosts=allowed_hosts,
            nodes_enabled=os.environ.get("NEXUS_NODES_ENABLED") == "1",
        )
