import os
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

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
    if not path:
        return os.environ.get(name) or None
    try:
        with Path(path).open(encoding="utf-8") as file:
            value = file.read(65537)
    except (OSError, UnicodeError):
        raise ValueError(f"The {name} secret file could not be read.") from None
    if len(value) > 65536 or not value.strip():
        raise ValueError(f"The {name} secret file is empty or too large.")
    if os.environ.get("NEXUS_PRODUCTION") == "1" and os.environ.get(name):
        raise ValueError(f"Configure {name} using its secret file only.")
    return value.rstrip("\r\n")


def https_url(value: str) -> str:
    parts = urlsplit(value)
    if (
        len(value) > 512
        or any(ord(char) < 33 or ord(char) > 126 for char in value)
        or any(char in value for char in "?#%\\")
        or parts.scheme != "https"
        or not parts.hostname
        or parts.username is not None
        or parts.password is not None
    ):
        raise ValueError(
            "OIDC addresses must be absolute HTTPS URLs without credentials, query or fragments."
        )
    _ = parts.port
    return value


@dataclass(frozen=True)
class OidcSettings:
    issuer: str
    origin: str
    client_id: str
    client_secret: str = field(repr=False)
    ca_file: str | None = None

    @property
    def redirect_uri(self) -> str:
        return self.origin + "/api/v1/auth/oidc/callback"

    @classmethod
    def from_env(cls, secure: bool) -> "OidcSettings | None":
        issuer = os.environ.get("NEXUS_OIDC_ISSUER")
        if not issuer:
            return None
        origin = https_url(os.environ.get("NEXUS_PUBLIC_ORIGIN", "")).rstrip("/")
        client_id = os.environ.get("NEXUS_OIDC_CLIENT_ID", "")
        client_secret = secret("NEXUS_OIDC_CLIENT_SECRET")
        if (
            not secure
            or urlsplit(origin).path
            or not 1 <= len(client_id) <= 256
            or not client_secret
            or len(client_secret) > 4096
        ):
            raise ValueError(
                "OIDC requires secure cookies, an HTTPS public origin, a client ID and a client secret."
            )
        return cls(
            https_url(issuer),
            origin,
            client_id,
            client_secret,
            os.environ.get("NEXUS_OIDC_CA_FILE") or None,
        )


def bounded_setting(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(os.environ.get(name, str(default)))
        if minimum <= value <= maximum:
            return value
    except ValueError:
        pass
    raise ValueError(f"{name} must be an integer between {minimum} and {maximum}.")


def rate_setting(name: str, default: int) -> int:
    return bounded_setting(name, default, 1, 100000)


@dataclass(frozen=True)
class Settings:
    database_url: str = "sqlite:///./nexus.db"
    docker_socket: str | None = None
    health_targets: frozenset[str] = frozenset()
    secure_cookies: bool = False
    runtime_scope: str = "host"
    catalog_dir: Path = (
        Path(__file__).resolve().parent / "../../../../catalog/templates"
    ).resolve()
    ai_targets: frozenset[str] = frozenset()
    litellm_url: str | None = None
    litellm_key: str | None = field(default=None, repr=False)
    ai_encryption_key: str | None = field(default=None, repr=False)
    allowed_hosts: tuple[str, ...] = DEFAULT_ALLOWED_HOSTS
    nodes_enabled: bool = False
    oidc: OidcSettings | None = None
    production: bool = False
    login_per_minute: int = 8
    account_per_minute: int = 3600
    api_peer_per_minute: int = 24000
    ai_previous_key: str | None = field(default=None, repr=False)
    monitor_interval_seconds: int = 30
    monitor_retention_days: int = 30
    alert_targets: frozenset[str] = frozenset()
    alert_smtp_hosts: frozenset[str] = frozenset()
    backup_key: str | None = field(default=None, repr=False)
    backup_dir: Path | None = None
    backup_targets: frozenset[str] = frozenset()
    backup_check_interval_seconds: int = 60
    model_dirs: tuple[Path, ...] = ()
    storage_bind_roots: tuple[Path, ...] = ()
    mcp_targets: frozenset[str] = frozenset()
    openlist_targets: frozenset[str] = frozenset()
    openlist_poll_interval_seconds: int = 60
    tavern_sync_socket: str | None = None
    tavern_sync_key: str | None = field(default=None, repr=False)
    tavern_sync_root: str = "/var/syncthing/Sync"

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
            alert_targets = frozenset(
                str(adapter.validate_python(target.strip())).rstrip("/")
                for target in os.environ.get("NEXUS_ALERT_TARGETS", "").split(",")
                if target.strip()
            )
            backup_targets = frozenset(
                str(adapter.validate_python(target.strip())).rstrip("/")
                for target in os.environ.get("NEXUS_BACKUP_TARGETS", "").split(",")
                if target.strip()
            )
            mcp_targets = frozenset(
                str(adapter.validate_python(target.strip())).rstrip("/")
                for target in os.environ.get("NEXUS_MCP_TARGETS", "").split(",")
                if target.strip()
            )
            openlist_targets = frozenset(
                str(adapter.validate_python(target.strip())).rstrip("/")
                for target in os.environ.get("NEXUS_OPENLIST_TARGETS", "").split(",")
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
        smtp_hosts = []
        for entry in os.environ.get("NEXUS_ALERT_SMTP_HOSTS", "").split(","):
            raw_host = entry.strip()
            if not raw_host:
                continue
            host_part, sep, port_part = raw_host.rpartition(":")
            if not sep or not host_part:
                raise ValueError(
                    "NEXUS_ALERT_SMTP_HOSTS entries must be host:port values."
                )
            try:
                norm_host = hostname(host_part)
                port_num = int(port_part)
                if not 1 <= port_num <= 65535:
                    raise ValueError
            except ValueError:
                raise ValueError(
                    "NEXUS_ALERT_SMTP_HOSTS entries must be valid host:port values."
                ) from None
            smtp_hosts.append(f"{norm_host}:{port_num}")
        secure = os.environ.get("NEXUS_SECURE_COOKIES") == "1"
        production = os.environ.get("NEXUS_PRODUCTION") == "1"
        if production:
            if not secure:
                raise ValueError("Production mode requires secure cookies.")
            for name in (
                "NEXUS_LITELLM_KEY",
                "NEXUS_AI_ENCRYPTION_KEY",
                "NEXUS_AI_PREVIOUS_KEY",
                "NEXUS_OIDC_CLIENT_SECRET",
                "NEXUS_BACKUP_KEY",
                "NEXUS_TAVERN_SYNC_KEY",
            ):
                if os.environ.get(name):
                    raise ValueError(f"Configure {name} using its secret file only.")
        tavern_sync_socket = os.environ.get("NEXUS_TAVERN_SYNC_SOCKET") or None
        tavern_sync_key = secret("NEXUS_TAVERN_SYNC_KEY")
        tavern_sync_root = os.environ.get(
            "NEXUS_TAVERN_SYNC_ROOT", cls.tavern_sync_root
        )
        root = PurePosixPath(tavern_sync_root)
        if tavern_sync_socket and (
            not Path(tavern_sync_socket).is_absolute()
            or not tavern_sync_key
            or not root.is_absolute()
            or len(root.parts) < 2
            or ".." in root.parts
            or root.as_posix() != tavern_sync_root
        ):
            raise ValueError(
                "SillyTavern sync requires an absolute socket path, an API key and an absolute hub directory."
            )
        return cls(
            database_url=os.environ.get("NEXUS_DATABASE_URL", cls.database_url),
            docker_socket=os.environ.get("NEXUS_DOCKER_SOCKET") or None,
            health_targets=allowed_targets,
            secure_cookies=secure,
            runtime_scope=os.environ.get("NEXUS_RUNTIME_SCOPE", "host"),
            catalog_dir=Path(os.environ.get("NEXUS_CATALOG_DIR", str(cls.catalog_dir))),
            ai_targets=ai_targets,
            litellm_url=litellm_url,
            litellm_key=secret("NEXUS_LITELLM_KEY"),
            ai_encryption_key=secret("NEXUS_AI_ENCRYPTION_KEY"),
            allowed_hosts=allowed_hosts,
            nodes_enabled=os.environ.get("NEXUS_NODES_ENABLED") == "1",
            oidc=OidcSettings.from_env(secure),
            production=production,
            login_per_minute=rate_setting("NEXUS_LOGIN_PER_MINUTE", 8),
            account_per_minute=rate_setting("NEXUS_ACCOUNT_PER_MINUTE", 3600),
            api_peer_per_minute=rate_setting("NEXUS_API_PEER_PER_MINUTE", 24000),
            ai_previous_key=secret("NEXUS_AI_PREVIOUS_KEY"),
            monitor_interval_seconds=bounded_setting(
                "NEXUS_MONITOR_INTERVAL_SECONDS", 30, 0, 3600
            ),
            monitor_retention_days=bounded_setting(
                "NEXUS_MONITOR_RETENTION_DAYS", 30, 1, 365
            ),
            alert_targets=alert_targets,
            alert_smtp_hosts=frozenset(smtp_hosts),
            backup_key=secret("NEXUS_BACKUP_KEY"),
            backup_dir=(
                Path(os.environ["NEXUS_BACKUP_DIR"])
                if os.environ.get("NEXUS_BACKUP_DIR")
                else None
            ),
            backup_targets=backup_targets,
            backup_check_interval_seconds=bounded_setting(
                "NEXUS_BACKUP_CHECK_INTERVAL_SECONDS", 60, 0, 3600
            ),
            model_dirs=tuple(
                Path(entry.strip())
                for entry in os.environ.get("NEXUS_MODEL_DIRS", "").split(",")
                if entry.strip()
            ),
            storage_bind_roots=tuple(
                Path(entry.strip())
                for entry in os.environ.get("NEXUS_STORAGE_BIND_ROOTS", "").split(",")
                if entry.strip()
            ),
            mcp_targets=mcp_targets,
            openlist_targets=openlist_targets,
            openlist_poll_interval_seconds=bounded_setting(
                "NEXUS_OPENLIST_POLL_INTERVAL_SECONDS", 60, 0, 3600
            ),
            tavern_sync_socket=tavern_sync_socket,
            tavern_sync_key=tavern_sync_key,
            tavern_sync_root=tavern_sync_root,
        )
