from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import inspect, select, text
from sqlalchemy.orm import Session

from nexus_server.config import Settings
from nexus_server.db import AuditEvent, build_engine
from nexus_server.main import create_app

SERVER_DIR = Path(__file__).resolve().parents[2] / "apps" / "server"


@pytest.fixture
def database(tmp_path, monkeypatch):
    url = f"sqlite:///{(tmp_path / 'test.db').as_posix()}"
    monkeypatch.setenv("NEXUS_DATABASE_URL", url)
    return url, Config(str(SERVER_DIR / "alembic.ini"))


def test_openlist_migration_preserves_existing_backup_history(database):
    url, config = database
    command.upgrade(config, "0024")
    engine = build_engine(url)
    try:
        with engine.begin() as db:
            db.execute(
                text(
                    "INSERT INTO backup_schedules "
                    "(id, name, enabled, interval_hours, retention_count, created_at, updated_at) "
                    "VALUES ('daily', 'Daily', 1, 24, 7, 1, 1)"
                )
            )
            db.execute(
                text(
                    "INSERT INTO backup_records "
                    "(id, schedule_id, filename, size_bytes, sha256, db_revision, trigger, status, created_at) "
                    "VALUES ('first', 'daily', 'daily-001.nxsbak', 10, 'test', '0024', 'scheduled', 'ready', 1)"
                )
            )
        for revision in ("0025", "0024", "0025"):
            if revision == "0024":
                command.downgrade(config, revision)
            else:
                command.upgrade(config, revision)
            schema = inspect(engine)
            assert ("openlist_instances" in schema.get_table_names()) == (
                revision == "0025"
            )
            columns = {
                column["name"] for column in schema.get_columns("backup_schedules")
            }
            assert ("remote_prune" in columns) == (revision == "0025")
            with engine.connect() as db:
                assert (
                    db.scalar(
                        text("SELECT schedule_id FROM backup_records WHERE id='first'")
                    )
                    == "daily"
                ), revision
                if revision == "0025":
                    assert (
                        db.scalar(
                            text(
                                "SELECT remote_prune FROM backup_schedules WHERE id='daily'"
                            )
                        )
                        == 0
                    )
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("before", "after", "seed", "reference"),
    [
        (
            "0011",
            "0012",
            [
                "INSERT INTO remote_nodes (id, public_key, name, tags, grants, registered_at) "
                "VALUES ('node', 'fixture', 'lab', '[]', '[]', 1)",
                "INSERT INTO node_nonces (node_id, nonce, expires_at) VALUES ('node', 'one', 2)",
            ],
            "SELECT node_id FROM node_nonces",
        ),
        (
            "0015",
            "0016",
            [
                "INSERT INTO ai_client_keys (id, name, token_hash, created_at) "
                "VALUES ('app', 'test', 'fixture', 1)",
                "INSERT INTO ai_usage (key_id, model, at, outcome) VALUES ('app', 'demo', 1, 'success')",
            ],
            "SELECT key_id FROM ai_usage",
        ),
        (
            "0017",
            "0018",
            [
                "INSERT INTO comfy_instances (id, name, base_url) VALUES ('instance', 'demo', 'http://localhost')",
                "INSERT INTO comfy_workflows (id, name, graph) VALUES ('flow', 'test', '{}')",
                "INSERT INTO comfy_runs (id, instance_id, workflow_id, state, event_count, artifacts, created_at, updated_at) "
                "VALUES ('run', 'instance', 'flow', 'succeeded', 0, '[]', 1, 1)",
                "INSERT INTO compute_jobs (id, task_type, priority, state, spec, created_at, updated_at, comfy_run_id) "
                "VALUES ('job', 'comfy', 1, 'succeeded', '{}', 1, 1, 'run')",
            ],
            "SELECT workflow_id FROM comfy_runs JOIN compute_jobs ON comfy_runs.id = compute_jobs.comfy_run_id",
        ),
    ],
)
def test_column_changes_keep_foreign_key_references(
    database, before, after, seed, reference
):
    url, config = database
    command.upgrade(config, before)
    engine = build_engine(url)
    try:
        with engine.begin() as db:
            for statement in seed:
                db.execute(text(statement))
            expected = db.scalar(text(reference))
            assert expected
        command.upgrade(config, after)
        command.downgrade(config, before)
        with engine.connect() as db:
            assert db.scalar(text(reference)) == expected
            assert not db.execute(text("PRAGMA foreign_key_check")).all()
    finally:
        engine.dispose()


def test_migration_upgrade_repeat_downgrade_and_restore(database):
    url, config = database
    command.upgrade(config, "0001")
    engine = build_engine(url)
    assert "users" not in inspect(engine).get_table_names()
    command.upgrade(config, "0003")
    assert "ai_models" not in inspect(engine).get_table_names()
    command.upgrade(config, "0004")
    assert "network_configurations" not in inspect(engine).get_table_names()
    command.upgrade(config, "0005")
    assert "remote_nodes" not in inspect(engine).get_table_names()
    command.upgrade(config, "0006")
    assert "compute_jobs" not in inspect(engine).get_table_names()
    command.upgrade(config, "head")
    command.upgrade(config, "head")
    command.check(config)
    try:
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT count(*) FROM remote_nodes")) == 0
            assert connection.scalar(text("SELECT count(*) FROM gpu_devices")) == 0
            assert (
                connection.scalar(text("SELECT revision FROM network_configurations"))
                == 0
            )
            assert set(connection.scalars(text("SELECT name FROM roles"))) == {
                "administrator",
                "developer",
                "operator",
                "viewer",
            }
        command.downgrade(config, "0006")
        assert "compute_jobs" not in inspect(engine).get_table_names()
        assert "remote_nodes" in inspect(engine).get_table_names()
        command.upgrade(config, "head")
        assert "service_heartbeats" in inspect(engine).get_table_names()
        assert "lmstudio_instances" in inspect(engine).get_table_names()
        assert "lmstudio_downloads" in inspect(engine).get_table_names()
        assert "ui_appearance" in inspect(engine).get_table_names()
        assert "alert_channels" in inspect(engine).get_table_names()
        assert "alert_rules" in inspect(engine).get_table_names()
        assert "alert_deliveries" in inspect(engine).get_table_names()
        command.downgrade(config, "0013")
        assert "alert_channels" not in inspect(engine).get_table_names()
        assert "alert_rules" not in inspect(engine).get_table_names()
        assert "alert_deliveries" not in inspect(engine).get_table_names()
        assert "ui_appearance" in inspect(engine).get_table_names()
        command.upgrade(config, "head")
        assert "alert_channels" in inspect(engine).get_table_names()
        assert "ollama_instances" in inspect(engine).get_table_names()
        assert "ollama_pulls" in inspect(engine).get_table_names()
        command.downgrade(config, "0014")
        assert "ollama_instances" not in inspect(engine).get_table_names()
        assert "ollama_pulls" not in inspect(engine).get_table_names()
        assert "alert_channels" in inspect(engine).get_table_names()
        command.upgrade(config, "head")
        assert "ollama_instances" in inspect(engine).get_table_names()
        ai_model_cols = {
            column["name"] for column in inspect(engine).get_columns("ai_models")
        }
        assert {
            "input_price_per_1m",
            "output_price_per_1m",
            "fallback_models",
        } <= ai_model_cols
        ai_key_cols = {
            column["name"] for column in inspect(engine).get_columns("ai_client_keys")
        }
        assert {
            "daily_token_limit",
            "monthly_token_limit",
            "daily_budget_usd",
            "monthly_budget_usd",
        } <= ai_key_cols
        ai_usage_cols = {
            column["name"] for column in inspect(engine).get_columns("ai_usage")
        }
        assert {"served_model", "fallback_used", "estimated_cost_usd"} <= ai_usage_cols
        command.downgrade(config, "0015")
        assert "fallback_models" not in {
            column["name"] for column in inspect(engine).get_columns("ai_models")
        }
        assert "daily_budget_usd" not in {
            column["name"] for column in inspect(engine).get_columns("ai_client_keys")
        }
        assert "estimated_cost_usd" not in {
            column["name"] for column in inspect(engine).get_columns("ai_usage")
        }
        command.upgrade(config, "head")
        assert "fallback_models" in {
            column["name"] for column in inspect(engine).get_columns("ai_models")
        }
        assert "backup_schedules" in inspect(engine).get_table_names()
        assert "backup_records" in inspect(engine).get_table_names()
        command.downgrade(config, "0016")
        assert "backup_schedules" not in inspect(engine).get_table_names()
        assert "backup_records" not in inspect(engine).get_table_names()
        command.upgrade(config, "head")
        assert "backup_schedules" in inspect(engine).get_table_names()
        assert "backup_records" in inspect(engine).get_table_names()
        assert "parameter_schema" in {
            column["name"] for column in inspect(engine).get_columns("comfy_workflows")
        }
        assert "parameters" in {
            column["name"] for column in inspect(engine).get_columns("comfy_runs")
        }
        command.downgrade(config, "0017")
        assert "parameter_schema" not in {
            column["name"] for column in inspect(engine).get_columns("comfy_workflows")
        }
        assert "parameters" not in {
            column["name"] for column in inspect(engine).get_columns("comfy_runs")
        }
        command.upgrade(config, "head")
        assert "parameter_schema" in {
            column["name"] for column in inspect(engine).get_columns("comfy_workflows")
        }
        assert "parameters" in {
            column["name"] for column in inspect(engine).get_columns("comfy_runs")
        }
        assert "model_assets" in inspect(engine).get_table_names()
        command.downgrade(config, "0018")
        assert "model_assets" not in inspect(engine).get_table_names()
        command.upgrade(config, "head")
        assert "model_assets" in inspect(engine).get_table_names()
        assert "mcp_servers" in inspect(engine).get_table_names()
        assert "mcp_clients" in inspect(engine).get_table_names()
        command.downgrade(config, "0019")
        assert "mcp_servers" not in inspect(engine).get_table_names()
        assert "mcp_clients" not in inspect(engine).get_table_names()
        command.upgrade(config, "head")
        assert "mcp_servers" in inspect(engine).get_table_names()
        assert "mcp_clients" in inspect(engine).get_table_names()
        assert "metric_samples" in inspect(engine).get_table_names()
        command.downgrade(config, "0020")
        assert "metric_samples" not in inspect(engine).get_table_names()
        command.upgrade(config, "head")
        assert "metric_samples" in inspect(engine).get_table_names()
        assert "custom_catalog_templates" in inspect(engine).get_table_names()
        command.downgrade(config, "0021")
        assert "custom_catalog_templates" not in inspect(engine).get_table_names()
        command.upgrade(config, "head")
        assert "custom_catalog_templates" in inspect(engine).get_table_names()
        assert "user_mfa" in inspect(engine).get_table_names()
        assert "login_session_meta" in inspect(engine).get_table_names()
        command.downgrade(config, "0022")
        assert "user_mfa" not in inspect(engine).get_table_names()
        assert "login_session_meta" not in inspect(engine).get_table_names()
        command.upgrade(config, "head")
        assert "user_mfa" in inspect(engine).get_table_names()
        assert "login_session_meta" in inspect(engine).get_table_names()
        assert "app_auth_apps" in inspect(engine).get_table_names()
        assert "app_auth_sessions" in inspect(engine).get_table_names()
        command.downgrade(config, "0023")
        assert "app_auth_apps" not in inspect(engine).get_table_names()
        assert "app_auth_sessions" not in inspect(engine).get_table_names()
        assert "user_mfa" in inspect(engine).get_table_names()
        command.upgrade(config, "head")
        assert "app_auth_apps" in inspect(engine).get_table_names()
        assert "app_auth_sessions" in inspect(engine).get_table_names()
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT count(*) FROM ui_appearance")) == 1
        command.downgrade(config, "0012")
        assert "ui_appearance" not in inspect(engine).get_table_names()
        command.upgrade(config, "head")
        assert "ui_appearance" in inspect(engine).get_table_names()
        with engine.connect() as connection:
            assert connection.scalar(text("SELECT count(*) FROM ui_appearance")) == 1
        node_columns = {
            column["name"] for column in inspect(engine).get_columns("remote_nodes")
        }
        assert {"maintenance_at", "maintenance_reason"} <= node_columns
        command.downgrade(config, "0011")
        node_columns = {
            column["name"] for column in inspect(engine).get_columns("remote_nodes")
        }
        assert "maintenance_at" not in node_columns
        assert "maintenance_reason" not in node_columns
        command.upgrade(config, "head")
        node_columns = {
            column["name"] for column in inspect(engine).get_columns("remote_nodes")
        }
        assert {"maintenance_at", "maintenance_reason"} <= node_columns
        command.downgrade(config, "0010")
        assert "lmstudio_instances" not in inspect(engine).get_table_names()
        assert "lmstudio_downloads" not in inspect(engine).get_table_names()
        assert "service_heartbeats" in inspect(engine).get_table_names()
        command.upgrade(config, "head")
        assert "lmstudio_instances" in inspect(engine).get_table_names()
        command.downgrade(config, "0009")
        assert "service_heartbeats" not in inspect(engine).get_table_names()
        assert "application_passwords" in inspect(engine).get_table_names()
        command.upgrade(config, "head")
        assert "service_heartbeats" in inspect(engine).get_table_names()
        assert "lmstudio_instances" in inspect(engine).get_table_names()
        command.downgrade(config, "0005")
        assert "remote_nodes" not in inspect(engine).get_table_names()
        assert "network_configurations" in inspect(engine).get_table_names()
        command.upgrade(config, "head")
        command.downgrade(config, "0003")
        assert "comfy_runs" not in inspect(engine).get_table_names()
        assert "users" in inspect(engine).get_table_names()
        command.upgrade(config, "head")
        assert "comfy_runs" in inspect(engine).get_table_names()
        command.downgrade(config, "base")
        assert "roles" not in inspect(engine).get_table_names()
        command.upgrade(config, "head")
        assert "roles" in inspect(engine).get_table_names()
    finally:
        engine.dispose()


def test_health_reflects_database_readiness(database):
    url, config = database
    with TestClient(create_app(Settings(url)), base_url="http://127.0.0.1") as client:
        unready = client.get("/api/v1/health")
        assert unready.status_code == 503
        assert unready.headers["cache-control"] == "no-store"
        assert unready.json() == {
            "error": {
                "code": "database_unavailable",
                "message": "The database is unavailable or requires migration.",
            }
        }

        command.upgrade(config, "head")
        ready = client.get("/api/v1/health")
        assert ready.status_code == 200
        assert ready.headers["cache-control"] == "no-store"
        assert ready.json() == {"status": "ok", "database": "ready"}


def test_api_error_contract_and_host_boundary(database):
    url, _ = database
    with TestClient(create_app(Settings(url)), base_url="http://localhost") as client:
        missing = client.get("/api/v1/missing")
        assert missing.status_code == 404
        assert missing.json() == {"error": {"code": "http_404", "message": "Not Found"}}
        assert (
            client.get(
                "/api/v1/health", headers={"host": "outside.example"}
            ).status_code
            == 400
        )
        preflight = client.options(
            "/api/v1/health",
            headers={
                "origin": "https://outside.example",
                "access-control-request-method": "GET",
            },
        )
        assert "access-control-allow-origin" not in preflight.headers


def test_sqlite_concurrent_read_then_write_avoids_lock_deadlock(database):
    url, config = database
    command.upgrade(config, "head")
    engine = build_engine(url)
    workers = 6
    rounds = 5
    barrier = Barrier(workers)

    def writer(worker_id: int) -> None:
        barrier.wait()
        for step in range(rounds):
            with Session(engine) as db:
                db.scalars(select(AuditEvent.id).limit(1)).all()
                db.add(
                    AuditEvent(
                        at=worker_id * 100 + step,
                        actor=f"worker-{worker_id}",
                        action="test.concurrent_write",
                        subject=f"{worker_id}:{step}",
                        outcome="ok",
                    )
                )
                db.commit()

    try:
        with engine.connect() as conn:
            assert conn.execute(text("PRAGMA journal_mode")).scalar().lower() == "wal"
            assert conn.execute(text("PRAGMA foreign_keys")).scalar() == 1
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(writer, idx) for idx in range(workers)]
            for future in futures:
                future.result()
        with Session(engine) as db:
            assert len(db.scalars(select(AuditEvent.id)).all()) == workers * rounds
    finally:
        engine.dispose()
