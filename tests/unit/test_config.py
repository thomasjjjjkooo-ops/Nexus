import pytest

from nexus_server.config import Settings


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
