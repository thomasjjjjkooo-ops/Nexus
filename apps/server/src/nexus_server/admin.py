import argparse
import re
from getpass import getpass
from time import time

from argon2 import PasswordHasher
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from nexus_server.config import Settings
from nexus_server.db import AuditEvent, User, build_engine

PASSWORD_HASHER = PasswordHasher()
USERNAME_PATTERN = r"[a-zA-Z0-9][a-zA-Z0-9_.-]{2,63}"


def create_admin(engine: Engine, username: str, password: str) -> None:
    if not re.fullmatch(USERNAME_PATTERN, username):
        raise ValueError(
            "Use 3–64 letters, digits, dots, underscores or hyphens for the username."
        )
    if not 12 <= len(password) <= 256:
        raise ValueError("The administrator password must contain 12–256 characters.")
    with Session(engine) as database:
        # The reserved primary key makes initialization a one-time database operation.
        database.add(
            User(
                id=1,
                username=username,
                password_hash=PASSWORD_HASHER.hash(password),
                role="administrator",
            )
        )
        database.add(
            AuditEvent(
                at=int(time()),
                actor=username,
                action="admin.initialize",
                outcome="success",
            )
        )
        try:
            database.commit()
        except IntegrityError as error:
            raise ValueError("An administrator is already initialized.") from error


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Initialize the local Nexus administrator."
    )
    parser.add_argument("username")
    args = parser.parse_args()
    password = getpass("Administrator password: ")
    if password != getpass("Repeat password: "):
        parser.exit(1, "Passwords do not match.\n")
    engine = build_engine(Settings.from_env().database_url)
    try:
        create_admin(engine, args.username, password)
    except ValueError as error:
        parser.exit(1, f"{error}\n")
    finally:
        engine.dispose()
    print("Administrator initialized.")


if __name__ == "__main__":
    main()
