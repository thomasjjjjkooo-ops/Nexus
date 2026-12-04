import os
from dataclasses import dataclass
from pathlib import Path

from pydantic import TypeAdapter, ValidationError

from nexus_server.network import WebURL


@dataclass(frozen=True)
class Settings:
    database_url: str = "sqlite:///./nexus.db"
    docker_socket: str | None = None
    health_targets: frozenset[str] = frozenset()
    secure_cookies: bool = False
    runtime_scope: str = "host"
    catalog_dir: Path = Path(__file__).resolve().parents[4] / "catalog" / "templates"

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
        except ValidationError:
            raise ValueError(
                "NEXUS_HEALTH_TARGETS must contain valid HTTP(S) probe URLs."
            ) from None
        return cls(
            database_url=os.environ.get("NEXUS_DATABASE_URL", cls.database_url),
            docker_socket=os.environ.get("NEXUS_DOCKER_SOCKET") or None,
            health_targets=allowed_targets,
            secure_cookies=os.environ.get("NEXUS_SECURE_COOKIES") == "1",
            runtime_scope=os.environ.get("NEXUS_RUNTIME_SCOPE", "host"),
            catalog_dir=Path(os.environ.get("NEXUS_CATALOG_DIR", str(cls.catalog_dir))),
        )
