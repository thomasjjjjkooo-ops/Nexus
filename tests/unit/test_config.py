from secrets import token_urlsafe

import pytest

from nexus_server.adapters.network_services import atomic_config
from nexus_server.config import Settings
from nexus_server.node_tls import create_tls_files


def test_defaults_to_local_database(monkeypatch):
    monkeypatch.delenv("NEXUS_DATABASE_URL", raising=False)
    monkeypatch.delenv("NEXUS_ALLOWED_HOSTS", raising=False)
    settings = Settings.from_env()
    assert settings.database_url == "sqlite:///./nexus.db"
    assert settings.allowed_hosts == ("127.0.0.1", "localhost", "api")


def test_database_url_can_be_injected(monkeypatch):
    url = "sqlite:///custom.db"
    monkeypatch.setenv("NEXUS_DATABASE_URL", url)
    assert Settings.from_env().database_url == url


def test_allowed_hosts_accepts_valid_domains_and_rejects_wildcards(monkeypatch):
    monkeypatch.setenv("NEXUS_ALLOWED_HOSTS", "Nexus.Example.COM, 10.0.0.5, localhost")
    assert Settings.from_env().allowed_hosts == (
        "127.0.0.1",
        "localhost",
        "api",
        "nexus.example.com",
        "10.0.0.5",
    )
    monkeypatch.setenv("NEXUS_ALLOWED_HOSTS", "*.example.com")
    with pytest.raises(ValueError, match="NEXUS_ALLOWED_HOSTS"):
        Settings.from_env()


def test_production_uses_file_secrets_and_configured_https_origin(
    tmp_path, monkeypatch
):
    key = token_urlsafe(32)
    location = tmp_path / "oidc-secret"
    location.write_text(key + "\n", encoding="utf-8")
    monkeypatch.setenv("NEXUS_PRODUCTION", "1")
    monkeypatch.setenv(
        "NEXUS_OIDC_ISSUER", "https://login.example/application/o/nexus/"
    )
    monkeypatch.setenv("NEXUS_PUBLIC_ORIGIN", "https://nexus.example:8443")
    monkeypatch.setenv("NEXUS_OIDC_CLIENT_ID", "nexus")
    monkeypatch.setenv("NEXUS_OIDC_CLIENT_SECRET_FILE", str(location))
    with pytest.raises(ValueError, match="secure cookies"):
        Settings.from_env()

    monkeypatch.setenv("NEXUS_SECURE_COOKIES", "1")
    settings = Settings.from_env()
    assert settings.oidc
    assert (
        settings.oidc.redirect_uri
        == "https://nexus.example:8443/api/v1/auth/oidc/callback"
    )
    assert settings.oidc.client_secret == key
    assert key not in repr(settings)

    monkeypatch.setenv("NEXUS_OIDC_CLIENT_SECRET", key)
    with pytest.raises(ValueError, match="secret file only") as failure:
        Settings.from_env()
    assert key not in str(failure.value)
    monkeypatch.delenv("NEXUS_OIDC_CLIENT_SECRET")
    monkeypatch.setenv("NEXUS_PUBLIC_ORIGIN", "http://nexus.example")
    with pytest.raises(ValueError, match="HTTPS"):
        Settings.from_env()


def test_atomic_config_replaces_existing_file_with_lf_utf8(tmp_path):
    target = tmp_path / "active"
    atomic_config(target, "first\nline\n")
    atomic_config(target, "second\n中文\n")
    raw = target.read_bytes()
    assert raw == "second\n中文\n".encode()
    assert b"\r\n" not in raw


def test_node_tls_writes_lf_pem_files(tmp_path):
    directory = tmp_path / "tls"
    create_tls_files(directory, ["127.0.0.1", "nexus.internal"])
    for name in ("ca.pem", "ca-key.pem", "server.pem", "server-key.pem"):
        data = (directory / name).read_bytes()
        assert data.startswith(b"-----BEGIN ")
        assert b"\r\n" not in data
