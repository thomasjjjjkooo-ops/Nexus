from nexus_server.config import Settings


def test_defaults_to_local_database(monkeypatch):
    monkeypatch.delenv("NEXUS_DATABASE_URL", raising=False)
    assert Settings.from_env().database_url == "sqlite:///./nexus.db"


def test_database_url_can_be_injected(monkeypatch):
    url = "sqlite:///custom.db"
    monkeypatch.setenv("NEXUS_DATABASE_URL", url)
    assert Settings.from_env().database_url == url
