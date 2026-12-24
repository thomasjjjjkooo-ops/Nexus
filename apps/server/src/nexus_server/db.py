import sqlite3

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    Float,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    event,
)
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from nexus_server.access import RoleName
from nexus_server.domain_types import (
    BackupStatus,
    BackupTrigger,
    OpenListAuthMode,
    ProviderKind,
    RemoteStorageKind,
    RemoteSyncStatus,
    VerificationStatus,
)


class Base(DeclarativeBase):
    pass


class Role(Base):
    __tablename__ = "roles"

    name: Mapped[str] = mapped_column(String(32), primary_key=True)


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(64), unique=True)
    password_hash: Mapped[str] = mapped_column(String(256))
    role: Mapped[RoleName] = mapped_column(String(32), ForeignKey(Role.name))
    disabled: Mapped[bool] = mapped_column(Boolean, default=False)


class OidcAccount(Base):
    __tablename__ = "oidc_accounts"

    issuer: Mapped[str] = mapped_column(String(512), primary_key=True)
    subject: Mapped[str] = mapped_column(String(255), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey(User.id, ondelete="CASCADE"), unique=True
    )


class OidcTransaction(Base):
    __tablename__ = "oidc_transactions"

    state_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    browser_hash: Mapped[str] = mapped_column(String(64))
    nonce: Mapped[str] = mapped_column(String(43))
    verifier: Mapped[str] = mapped_column(String(43))
    expires_at: Mapped[int] = mapped_column(BigInteger, index=True)


class LoginSession(Base):
    __tablename__ = "login_sessions"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey(User.id, ondelete="CASCADE"))
    expires_at: Mapped[int] = mapped_column(BigInteger, index=True)


class LoginSessionMeta(Base):
    __tablename__ = "login_session_meta"

    token_hash: Mapped[str] = mapped_column(
        ForeignKey(LoginSession.token_hash, ondelete="CASCADE"), primary_key=True
    )
    created_at: Mapped[int] = mapped_column(BigInteger)
    last_seen_at: Mapped[int] = mapped_column(BigInteger)
    user_agent: Mapped[str | None] = mapped_column(String(256))
    client_ip: Mapped[str | None] = mapped_column(String(64))


class UserMfa(Base):
    __tablename__ = "user_mfa"

    user_id: Mapped[int] = mapped_column(
        ForeignKey(User.id, ondelete="CASCADE"), primary_key=True
    )
    secret_encrypted: Mapped[str] = mapped_column(Text)
    recovery_hashes: Mapped[list[str]] = mapped_column(JSON, default=list)
    enabled_at: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[int] = mapped_column(BigInteger)


class Application(Base):
    __tablename__ = "applications"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    kind: Mapped[str] = mapped_column(String(16))
    ui_url: Mapped[str] = mapped_column(String(2048))
    health_url: Mapped[str | None] = mapped_column(String(2048))
    container_id: Mapped[str | None] = mapped_column(String(64), unique=True)


class ServiceHeartbeat(Base):
    __tablename__ = "service_heartbeats"
    __table_args__ = (
        Index("ix_service_heartbeats_app_checked", "application_id", "checked_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    application_id: Mapped[str] = mapped_column(
        ForeignKey(Application.id, ondelete="CASCADE")
    )
    checked_at: Mapped[int] = mapped_column(BigInteger, index=True)
    status: Mapped[str] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(16))
    health: Mapped[str] = mapped_column(String(16))
    latency_ms: Mapped[int | None] = mapped_column(BigInteger)


class ApplicationPassword(Base):
    __tablename__ = "application_passwords"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    application: Mapped[str] = mapped_column(String(100))
    username: Mapped[str] = mapped_column(String(160))
    encrypted_password: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[int] = mapped_column(BigInteger)


class AuditEvent(Base):
    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[int] = mapped_column(BigInteger)
    actor: Mapped[str | None] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(48))
    subject: Mapped[str | None] = mapped_column(String(100))
    outcome: Mapped[str] = mapped_column(String(16))


class Deployment(Base):
    __tablename__ = "deployments"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    template_id: Mapped[str] = mapped_column(String(48))
    state: Mapped[str] = mapped_column(String(16))
    plan: Mapped[dict] = mapped_column(JSON)
    volume_names: Mapped[list[str]] = mapped_column(JSON)
    last_operation_id: Mapped[str] = mapped_column(String(36))


class DeploymentOperation(Base):
    __tablename__ = "deployment_operations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    deployment_id: Mapped[str] = mapped_column(ForeignKey(Deployment.id), index=True)
    actor: Mapped[str] = mapped_column(String(64))
    kind: Mapped[str] = mapped_column(String(16))
    state: Mapped[str] = mapped_column(String(16), index=True)
    step: Mapped[str] = mapped_column(String(32))
    started_from: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[int] = mapped_column(BigInteger)
    updated_at: Mapped[int] = mapped_column(BigInteger)
    plan: Mapped[dict] = mapped_column(JSON)
    restart_previous: Mapped[bool] = mapped_column(Boolean, default=False)
    remove_data: Mapped[bool] = mapped_column(Boolean, default=False)
    error: Mapped[str | None] = mapped_column(Text)


class AiProvider(Base):
    __tablename__ = "ai_providers"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    kind: Mapped[ProviderKind] = mapped_column(String(32))
    api_base: Mapped[str | None] = mapped_column(String(2048))
    credential: Mapped[str | None] = mapped_column(Text)


class AiModel(Base):
    __tablename__ = "ai_models"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    provider_id: Mapped[str] = mapped_column(ForeignKey(AiProvider.id), index=True)
    upstream_name: Mapped[str] = mapped_column(String(160))
    remote_id: Mapped[str] = mapped_column(String(160))
    input_price_per_1m: Mapped[float | None] = mapped_column(Float)
    output_price_per_1m: Mapped[float | None] = mapped_column(Float)
    fallback_models: Mapped[list[str]] = mapped_column(JSON, default=list)


class AiClientKey(Base):
    __tablename__ = "ai_client_keys"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    created_at: Mapped[int] = mapped_column(BigInteger)
    revoked_at: Mapped[int | None] = mapped_column(BigInteger)
    daily_token_limit: Mapped[int | None] = mapped_column(BigInteger)
    monthly_token_limit: Mapped[int | None] = mapped_column(BigInteger)
    daily_budget_usd: Mapped[float | None] = mapped_column(Float)
    monthly_budget_usd: Mapped[float | None] = mapped_column(Float)


class AiUsage(Base):
    __tablename__ = "ai_usage"

    id: Mapped[int] = mapped_column(primary_key=True)
    key_id: Mapped[str] = mapped_column(ForeignKey(AiClientKey.id), index=True)
    model: Mapped[str] = mapped_column(String(100))
    served_model: Mapped[str | None] = mapped_column(String(100))
    fallback_used: Mapped[bool] = mapped_column(Boolean, default=False)
    at: Mapped[int] = mapped_column(BigInteger, index=True)
    input_tokens: Mapped[int | None] = mapped_column(BigInteger)
    output_tokens: Mapped[int | None] = mapped_column(BigInteger)
    estimated_cost_usd: Mapped[float | None] = mapped_column(Float)
    duration_ms: Mapped[int | None] = mapped_column(BigInteger)
    first_token_ms: Mapped[int | None] = mapped_column(BigInteger)
    outcome: Mapped[str] = mapped_column(String(16))


class ComfyInstance(Base):
    __tablename__ = "comfy_instances"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    base_url: Mapped[str] = mapped_column(String(2048), unique=True)


class ComfyWorkflow(Base):
    __tablename__ = "comfy_workflows"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    graph: Mapped[dict] = mapped_column(JSON)
    parameter_schema: Mapped[list[dict]] = mapped_column(JSON, default=list)


class ComfyRun(Base):
    __tablename__ = "comfy_runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    instance_id: Mapped[str] = mapped_column(ForeignKey(ComfyInstance.id))
    workflow_id: Mapped[str] = mapped_column(ForeignKey(ComfyWorkflow.id))
    state: Mapped[str] = mapped_column(String(20), index=True)
    prompt_id: Mapped[str | None] = mapped_column(String(80))
    event: Mapped[str | None] = mapped_column(String(32))
    event_count: Mapped[int] = mapped_column(BigInteger)
    node: Mapped[str | None] = mapped_column(String(100))
    progress_value: Mapped[int | None] = mapped_column(BigInteger)
    progress_max: Mapped[int | None] = mapped_column(BigInteger)
    artifacts: Mapped[list[dict]] = mapped_column(JSON)
    parameters: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[int] = mapped_column(BigInteger)
    updated_at: Mapped[int] = mapped_column(BigInteger)


def build_engine(database_url: str) -> Engine:
    url = make_url(database_url)
    connect_args = {}
    if url.get_backend_name() == "sqlite":
        connect_args = {"timeout": 10.0}
    engine = create_engine(url, connect_args=connect_args, hide_parameters=True)
    if url.get_backend_name() == "sqlite":
        event.listen(engine, "connect", enable_foreign_keys)
        event.listen(engine, "begin", begin_sqlite_transaction)
    return engine


def enable_foreign_keys(connection, _record) -> None:
    connection.isolation_level = None
    connection.execute("PRAGMA foreign_keys=ON")
    connection.execute("PRAGMA busy_timeout=10000")
    if connection.execute("PRAGMA database_list").fetchone()[2]:
        try:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("PRAGMA synchronous=NORMAL")
        except sqlite3.OperationalError:
            pass


def begin_sqlite_transaction(connection) -> None:
    connection.exec_driver_sql("BEGIN IMMEDIATE")


class NetworkConfiguration(Base):
    __tablename__ = "network_configurations"

    id: Mapped[int] = mapped_column(primary_key=True)
    revision: Mapped[int] = mapped_column()
    policy: Mapped[dict] = mapped_column(JSON)
    pending: Mapped[bool] = mapped_column(Boolean)
    result: Mapped[str] = mapped_column(String(32))


class RemoteNode(Base):
    __tablename__ = "remote_nodes"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    public_key: Mapped[str] = mapped_column(String(43), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    group_name: Mapped[str | None] = mapped_column(String(80))
    tags: Mapped[list[str]] = mapped_column(JSON)
    grants: Mapped[list[str]] = mapped_column(JSON)
    report: Mapped[dict | None] = mapped_column(JSON)
    registered_at: Mapped[int] = mapped_column(BigInteger)
    last_seen: Mapped[int | None] = mapped_column(BigInteger)
    revoked_at: Mapped[int | None] = mapped_column(BigInteger)
    maintenance_at: Mapped[int | None] = mapped_column(BigInteger)
    maintenance_reason: Mapped[str | None] = mapped_column(String(200))


class NodeInvitation(Base):
    __tablename__ = "node_invitations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    name: Mapped[str] = mapped_column(String(100))
    grants: Mapped[list[str]] = mapped_column(JSON)
    created_at: Mapped[int] = mapped_column(BigInteger)
    expires_at: Mapped[int] = mapped_column(BigInteger)
    used_at: Mapped[int | None] = mapped_column(BigInteger)
    revoked_at: Mapped[int | None] = mapped_column(BigInteger)


class NodeNonce(Base):
    __tablename__ = "node_nonces"

    node_id: Mapped[str] = mapped_column(
        ForeignKey("remote_nodes.id"), primary_key=True
    )
    nonce: Mapped[str] = mapped_column(String(22), primary_key=True)
    expires_at: Mapped[int] = mapped_column(BigInteger, index=True)


class NodeOperation(Base):
    __tablename__ = "node_operations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    node_id: Mapped[str] = mapped_column(ForeignKey("remote_nodes.id"), index=True)
    container_id: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(12))
    state: Mapped[str] = mapped_column(String(16))
    created_at: Mapped[int] = mapped_column(BigInteger)
    expires_at: Mapped[int] = mapped_column(BigInteger)
    dispatched_at: Mapped[int | None] = mapped_column(BigInteger)
    finished_at: Mapped[int | None] = mapped_column(BigInteger)
    error: Mapped[str | None] = mapped_column(String(32))
    log_text: Mapped[str | None] = mapped_column(Text)
    truncated: Mapped[bool] = mapped_column(Boolean)


class GpuDevice(Base):
    __tablename__ = "gpu_devices"

    node_id: Mapped[str] = mapped_column(
        ForeignKey("remote_nodes.id"), primary_key=True
    )
    identity: Mapped[str] = mapped_column(String(100), primary_key=True)
    sampled_at: Mapped[int] = mapped_column(BigInteger)
    metrics: Mapped[dict] = mapped_column(JSON)


class ComputeJob(Base):
    __tablename__ = "compute_jobs"

    owner_id: Mapped[int | None] = mapped_column(ForeignKey(User.id), index=True)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    task_type: Mapped[str] = mapped_column(String(24))
    priority: Mapped[int] = mapped_column()
    state: Mapped[str] = mapped_column(String(20), index=True)
    spec: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[int] = mapped_column(BigInteger)
    updated_at: Mapped[int] = mapped_column(BigInteger)
    executor_id: Mapped[str | None] = mapped_column(String(60))
    device: Mapped[str | None] = mapped_column(String(170))
    executor_lock: Mapped[str | None] = mapped_column(String(60), unique=True)
    device_lock: Mapped[str | None] = mapped_column(String(170), unique=True)
    comfy_run_id: Mapped[str | None] = mapped_column(ForeignKey("comfy_runs.id"))
    message: Mapped[str | None] = mapped_column(String(80))
    result: Mapped[dict | None] = mapped_column(JSON)


class ComputeModel(Base):
    __tablename__ = "compute_models"

    executor_id: Mapped[str] = mapped_column(String(60), primary_key=True)
    name: Mapped[str] = mapped_column(String(180), primary_key=True)
    owned: Mapped[bool] = mapped_column(Boolean)
    last_used_at: Mapped[int] = mapped_column(BigInteger)
    observed_state: Mapped[str] = mapped_column(String(24))


class LmStudioInstance(Base):
    __tablename__ = "lmstudio_instances"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    base_url: Mapped[str] = mapped_column(String(2048), unique=True)
    credential: Mapped[str | None] = mapped_column(Text)
    default_load_config: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[int] = mapped_column(BigInteger)
    updated_at: Mapped[int] = mapped_column(BigInteger)


class LmStudioDownload(Base):
    __tablename__ = "lmstudio_downloads"
    __table_args__ = (
        Index("ix_lmstudio_downloads_instance_created", "instance_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    instance_id: Mapped[str] = mapped_column(
        ForeignKey(LmStudioInstance.id, ondelete="CASCADE")
    )
    job_id: Mapped[str] = mapped_column(String(128))
    model: Mapped[str] = mapped_column(String(240))
    quantization: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(32))
    total_size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    downloaded_bytes: Mapped[int | None] = mapped_column(BigInteger)
    bytes_per_second: Mapped[float | None] = mapped_column(Float)
    created_at: Mapped[int] = mapped_column(BigInteger)
    updated_at: Mapped[int] = mapped_column(BigInteger)


class UiAppearance(Base):
    __tablename__ = "ui_appearance"

    id: Mapped[int] = mapped_column(primary_key=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    custom_css: Mapped[str] = mapped_column(Text, default="")
    updated_at: Mapped[int | None] = mapped_column(BigInteger)
    updated_by: Mapped[str | None] = mapped_column(String(64))


class AlertChannel(Base):
    __tablename__ = "alert_channels"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    kind: Mapped[str] = mapped_column(String(24))
    target: Mapped[str] = mapped_column(String(2048))
    config: Mapped[dict] = mapped_column(JSON)
    secret_encrypted: Mapped[str | None] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean)
    created_at: Mapped[int] = mapped_column(BigInteger)
    updated_at: Mapped[int] = mapped_column(BigInteger)


class AlertRule(Base):
    __tablename__ = "alert_rules"
    __table_args__ = (Index("ix_alert_rules_event_enabled", "event_type", "enabled"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), unique=True)
    event_type: Mapped[str] = mapped_column(String(40))
    channel_id: Mapped[str] = mapped_column(
        ForeignKey(AlertChannel.id, ondelete="CASCADE")
    )
    enabled: Mapped[bool] = mapped_column(Boolean)
    target_filter: Mapped[str | None] = mapped_column(String(160))
    threshold: Mapped[float | None] = mapped_column(Float)
    cooldown_seconds: Mapped[int] = mapped_column()
    silence_during_maintenance: Mapped[bool] = mapped_column(Boolean)
    last_triggered_at: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[int] = mapped_column(BigInteger)
    updated_at: Mapped[int] = mapped_column(BigInteger)


class AlertDelivery(Base):
    __tablename__ = "alert_deliveries"
    __table_args__ = (Index("ix_alert_deliveries_created_at", "created_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    rule_id: Mapped[str | None] = mapped_column(
        ForeignKey(AlertRule.id, ondelete="SET NULL")
    )
    channel_id: Mapped[str | None] = mapped_column(
        ForeignKey(AlertChannel.id, ondelete="SET NULL")
    )
    channel_name: Mapped[str] = mapped_column(String(100))
    event_type: Mapped[str] = mapped_column(String(40))
    severity: Mapped[str] = mapped_column(String(16))
    subject: Mapped[str] = mapped_column(String(200))
    summary: Mapped[str] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(24))
    error: Mapped[str | None] = mapped_column(String(240))
    created_at: Mapped[int] = mapped_column(BigInteger)


class OllamaInstance(Base):
    __tablename__ = "ollama_instances"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    base_url: Mapped[str] = mapped_column(String(2048), unique=True)
    credential: Mapped[str | None] = mapped_column(Text)
    default_keep_alive: Mapped[str] = mapped_column(String(32))
    created_at: Mapped[int] = mapped_column(BigInteger)
    updated_at: Mapped[int] = mapped_column(BigInteger)


class OllamaPull(Base):
    __tablename__ = "ollama_pulls"
    __table_args__ = (
        Index("ix_ollama_pulls_instance_created", "instance_id", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    instance_id: Mapped[str] = mapped_column(
        ForeignKey(OllamaInstance.id, ondelete="CASCADE")
    )
    model: Mapped[str] = mapped_column(String(240))
    status: Mapped[str] = mapped_column(String(32))
    detail: Mapped[str | None] = mapped_column(String(240))
    total_bytes: Mapped[int | None] = mapped_column(BigInteger)
    completed_bytes: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[int] = mapped_column(BigInteger)
    updated_at: Mapped[int] = mapped_column(BigInteger)


class BackupSchedule(Base):
    __tablename__ = "backup_schedules"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    interval_hours: Mapped[int] = mapped_column()
    retention_count: Mapped[int] = mapped_column()
    remote_kind: Mapped[RemoteStorageKind | None] = mapped_column(String(24))
    remote_url: Mapped[str | None] = mapped_column(String(2048))
    remote_username: Mapped[str | None] = mapped_column(String(200))
    remote_secret_encrypted: Mapped[str | None] = mapped_column(Text)
    remote_prune: Mapped[bool] = mapped_column(Boolean, default=False)
    last_run_at: Mapped[int | None] = mapped_column(BigInteger)
    next_run_at: Mapped[int | None] = mapped_column(BigInteger)
    last_status: Mapped[str | None] = mapped_column(String(24))
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[int] = mapped_column(BigInteger)
    updated_at: Mapped[int] = mapped_column(BigInteger)


class BackupRecord(Base):
    __tablename__ = "backup_records"
    __table_args__ = (Index("ix_backup_records_created_at", "created_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    schedule_id: Mapped[str | None] = mapped_column(
        ForeignKey(BackupSchedule.id, ondelete="SET NULL")
    )
    filename: Mapped[str] = mapped_column(String(200), unique=True)
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str] = mapped_column(String(64))
    db_revision: Mapped[str] = mapped_column(String(32))
    trigger: Mapped[BackupTrigger] = mapped_column(String(24))
    status: Mapped[BackupStatus] = mapped_column(String(24))
    verified_at: Mapped[int | None] = mapped_column(BigInteger)
    verify_status: Mapped[VerificationStatus | None] = mapped_column(String(24))
    remote_synced_at: Mapped[int | None] = mapped_column(BigInteger)
    remote_status: Mapped[RemoteSyncStatus | None] = mapped_column(String(24))
    error: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[int] = mapped_column(BigInteger)


class ModelAsset(Base):
    __tablename__ = "model_assets"
    __table_args__ = (
        UniqueConstraint(
            "node_id", "root_label", "rel_path", name="uq_model_assets_location"
        ),
        Index("ix_model_assets_fingerprint", "fingerprint"),
        Index("ix_model_assets_node_id", "node_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    source: Mapped[str] = mapped_column(String(16))
    node_id: Mapped[str] = mapped_column(String(64), default="")
    node_name: Mapped[str] = mapped_column(String(100))
    root_label: Mapped[str] = mapped_column(String(100))
    rel_path: Mapped[str] = mapped_column(String(500))
    name: Mapped[str] = mapped_column(String(255))
    extension: Mapped[str] = mapped_column(String(24))
    category: Mapped[str] = mapped_column(String(32))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    modified_at: Mapped[int] = mapped_column(BigInteger)
    fingerprint: Mapped[str] = mapped_column(String(64))
    scanned_at: Mapped[int] = mapped_column(BigInteger)


class McpServer(Base):
    __tablename__ = "mcp_servers"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    transport: Mapped[str] = mapped_column(String(24))
    url: Mapped[str] = mapped_column(String(2048))
    auth_header_name: Mapped[str | None] = mapped_column(String(64))
    auth_secret_encrypted: Mapped[str | None] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(24), default="unknown")
    protocol_version: Mapped[str | None] = mapped_column(String(40))
    server_info: Mapped[dict] = mapped_column(JSON, default=dict)
    tools: Mapped[list] = mapped_column(JSON, default=list)
    last_latency_ms: Mapped[int | None] = mapped_column()
    last_error: Mapped[str | None] = mapped_column(Text)
    last_checked_at: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[int] = mapped_column(BigInteger)
    updated_at: Mapped[int] = mapped_column(BigInteger)


class McpClient(Base):
    __tablename__ = "mcp_clients"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    token_prefix: Mapped[str] = mapped_column(String(24))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    allowed_server_ids: Mapped[list] = mapped_column(JSON, default=list)
    revoked_at: Mapped[int | None] = mapped_column(BigInteger)
    last_used_at: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[int] = mapped_column(BigInteger)


class MetricSample(Base):
    __tablename__ = "metric_samples"
    __table_args__ = (Index("ix_metric_samples_scope_time", "scope", "sampled_at"),)

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    scope: Mapped[str] = mapped_column(String(128))
    sampled_at: Mapped[int] = mapped_column(BigInteger)
    cpu_percent: Mapped[float | None] = mapped_column(Float)
    memory_percent: Mapped[float | None] = mapped_column(Float)
    disk_percent: Mapped[float | None] = mapped_column(Float)
    net_rx_bytes: Mapped[int | None] = mapped_column(BigInteger)
    net_tx_bytes: Mapped[int | None] = mapped_column(BigInteger)
    gpu_util: Mapped[float | None] = mapped_column(Float)
    gpu_vram_percent: Mapped[float | None] = mapped_column(Float)
    gpu_temp_c: Mapped[float | None] = mapped_column(Float)
    gpu_power_w: Mapped[float | None] = mapped_column(Float)


class CustomCatalogTemplate(Base):
    __tablename__ = "custom_catalog_templates"

    id: Mapped[str] = mapped_column(String(48), primary_key=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    yaml_text: Mapped[str] = mapped_column(Text, nullable=False)
    created_by: Mapped[str] = mapped_column(String(100), nullable=False)
    created_at: Mapped[int] = mapped_column(BigInteger, nullable=False)
    updated_at: Mapped[int] = mapped_column(BigInteger, nullable=False)


class AppAuthApp(Base):
    __tablename__ = "app_auth_apps"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    slug: Mapped[str] = mapped_column(String(48), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[str | None] = mapped_column(String(240), nullable=True)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    allowed_roles: Mapped[list[RoleName]] = mapped_column(
        JSON, default=list, nullable=False
    )
    session_ttl_seconds: Mapped[int] = mapped_column(default=28800, nullable=False)
    ingress_host: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[int] = mapped_column(BigInteger, nullable=False)
    updated_at: Mapped[int] = mapped_column(BigInteger, nullable=False)


class AppAuthSession(Base):
    __tablename__ = "app_auth_sessions"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey(User.id, ondelete="CASCADE"), index=True
    )
    app_slug: Mapped[str | None] = mapped_column(String(48), nullable=True)
    host: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[int] = mapped_column(BigInteger, nullable=False)
    last_seen_at: Mapped[int] = mapped_column(BigInteger, nullable=False)
    expires_at: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    user_agent: Mapped[str | None] = mapped_column(String(256), nullable=True)
    client_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)


class OpenListInstance(Base):
    __tablename__ = "openlist_instances"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    base_url: Mapped[str] = mapped_column(String(2048), nullable=False)
    webdav_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    auth_mode: Mapped[OpenListAuthMode] = mapped_column(
        String(16), default="token", nullable=False
    )
    username: Mapped[str | None] = mapped_column(String(160), nullable=True)
    token_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    poll_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_checked_at: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    last_status: Mapped[str | None] = mapped_column(String(24), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    storage_total: Mapped[int] = mapped_column(default=0, nullable=False)
    storage_healthy: Mapped[int] = mapped_column(default=0, nullable=False)
    storage_unhealthy: Mapped[int] = mapped_column(default=0, nullable=False)
    unhealthy_mounts: Mapped[list[str]] = mapped_column(
        JSON, default=list, nullable=False
    )
    created_at: Mapped[int] = mapped_column(BigInteger, nullable=False)
    updated_at: Mapped[int] = mapped_column(BigInteger, nullable=False)
