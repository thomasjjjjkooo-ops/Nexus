"""Rewrap stored Nexus AI provider credentials using the configured current key."""

import argparse
from time import time

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from nexus_server.adapters.litellm import Vault
from nexus_server.config import Settings
from nexus_server.db import AiProvider, AuditEvent, build_engine
from nexus_server.problem import ApiProblem


def rewrap(database: Session, vault: Vault) -> int:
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
    database.add(
        AuditEvent(
            at=int(time()),
            action="secrets.rewrap",
            outcome="success",
            subject=str(len(credentials)),
        )
    )
    return len(credentials)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.parse_args()
    settings = Settings.from_env()
    if not settings.ai_encryption_key or not settings.ai_previous_key:
        parser.exit(1, "Configure the current and previous encryption key files.\n")
    engine = build_engine(settings.database_url)
    try:
        with Session(engine) as database:
            count = rewrap(
                database, Vault(settings.ai_encryption_key, settings.ai_previous_key)
            )
            database.commit()
    except (ApiProblem, ValueError):
        parser.exit(
            1, "The credentials could not be rotated. Check the configured keys.\n"
        )
    finally:
        engine.dispose()
    print(f"Rewrapped {count} provider credentials.")


if __name__ == "__main__":
    main()
