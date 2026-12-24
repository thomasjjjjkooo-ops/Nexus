"""Rewrap stored Nexus provider credentials and application passwords."""

import argparse
from time import time

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from nexus_server.config import Settings
from nexus_server.db import (
    AiProvider,
    AlertChannel,
    ApplicationPassword,
    AuditEvent,
    BackupSchedule,
    LmStudioInstance,
    McpServer,
    OllamaInstance,
    OpenListInstance,
    UserMfa,
    build_engine,
)
from nexus_server.problem import ApiProblem
from nexus_server.secrets import Vault


def rewrap(database: Session, vault: Vault, password_vault: Vault) -> int:
    # Lock writers before taking the snapshot, so rotation is all-or-nothing.
    database.execute(
        update(AiProvider)
        .where(AiProvider.credential.is_not(None))
        .values(credential=AiProvider.credential)
    )
    credentials = database.scalars(
        select(AiProvider).where(AiProvider.credential.is_not(None))
    ).all()
    for item in credentials:
        item.credential = vault.rotate(item.credential)
    lmstudio_credentials = database.scalars(
        select(LmStudioInstance).where(LmStudioInstance.credential.is_not(None))
    ).all()
    for item in lmstudio_credentials:
        item.credential = vault.rotate(item.credential)
    ollama_credentials = database.scalars(
        select(OllamaInstance).where(OllamaInstance.credential.is_not(None))
    ).all()
    for item in ollama_credentials:
        item.credential = vault.rotate(item.credential)
    alert_count = 0
    for item in database.scalars(select(AlertChannel)):
        if item.secret_encrypted:
            item.secret_encrypted = vault.rotate(item.secret_encrypted)
            alert_count += 1
        if item.kind == "dingtalk":
            config = dict(item.config or {})
            legacy = config.pop("access_token", None)
            if encrypted := config.get("access_token_encrypted"):
                config["access_token_encrypted"] = vault.rotate(encrypted)
                alert_count += 1
            elif legacy:
                config["access_token_encrypted"] = vault.seal(str(legacy))
                alert_count += 1
            item.config = config
    backup_credentials = database.scalars(
        select(BackupSchedule).where(
            BackupSchedule.remote_secret_encrypted.is_not(None)
        )
    ).all()
    for item in backup_credentials:
        item.remote_secret_encrypted = vault.rotate(item.remote_secret_encrypted)
    mcp_credentials = database.scalars(
        select(McpServer).where(McpServer.auth_secret_encrypted.is_not(None))
    ).all()
    for item in mcp_credentials:
        item.auth_secret_encrypted = vault.rotate(item.auth_secret_encrypted)
    openlist_credentials = database.scalars(
        select(OpenListInstance).where(OpenListInstance.token_encrypted.is_not(None))
    ).all()
    for item in openlist_credentials:
        item.token_encrypted = vault.rotate(item.token_encrypted)
    mfa_secrets = database.scalars(select(UserMfa)).all()
    for item in mfa_secrets:
        item.secret_encrypted = vault.rotate(item.secret_encrypted)
    passwords = database.scalars(select(ApplicationPassword)).all()
    for item in passwords:
        item.encrypted_password = password_vault.rotate(item.encrypted_password)
    count = (
        len(credentials)
        + len(lmstudio_credentials)
        + len(ollama_credentials)
        + alert_count
        + len(backup_credentials)
        + len(mcp_credentials)
        + len(openlist_credentials)
        + len(mfa_secrets)
        + len(passwords)
    )
    database.add(
        AuditEvent(
            at=int(time()),
            action="secrets.rewrap",
            outcome="success",
            subject=str(count),
        )
    )
    return count


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    settings = Settings.from_env()
    if not settings.ai_encryption_key or not settings.ai_previous_key:
        parser.exit(1, "Configure the current and previous encryption key files.\n")
    engine = build_engine(settings.database_url)
    try:
        with Session(engine) as database:
            keys = settings.ai_encryption_key, settings.ai_previous_key
            count = rewrap(database, Vault(*keys), Vault(*keys, scope="password"))
            database.commit()
    except (ApiProblem, ValueError):
        parser.exit(
            1, "The credentials could not be rotated. Check the configured keys.\n"
        )
    finally:
        engine.dispose()
    print(f"Rewrapped {count} stored credentials.")


if __name__ == "__main__":
    main()
