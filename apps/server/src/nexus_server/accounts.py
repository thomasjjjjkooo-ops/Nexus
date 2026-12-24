"""Manage explicitly enrolled OIDC identities and emergency local access."""

import argparse
import re
from getpass import getpass
from time import time

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from nexus_server.access import ROLES, RoleName
from nexus_server.admin import PASSWORD_HASHER, USERNAME_PATTERN
from nexus_server.config import Settings
from nexus_server.db import (
    AppAuthSession,
    AuditEvent,
    LoginSession,
    OidcAccount,
    User,
    build_engine,
)


def enroll(
    database: Session, issuer: str, subject: str, username: str, role: str
) -> None:
    if not re.fullmatch(USERNAME_PATTERN, username) or not re.fullmatch(
        r"[!-~]{1,255}", subject
    ):
        raise ValueError(
            "Use a valid Nexus username and the provider's exact subject identifier."
        )
    if role not in ROLES:
        raise ValueError("Invalid account role.")
    user = User(username=username, password_hash="!", role=role)  # noqa: S106 - an unusable hash
    database.add(user)
    database.flush()
    database.add(OidcAccount(issuer=issuer, subject=subject, user_id=user.id))
    revoke_and_audit(database, user, "account.enroll")


def revoke_and_audit(database: Session, user: User, action: str) -> None:
    database.execute(delete(LoginSession).where(LoginSession.user_id == user.id))
    database.execute(delete(AppAuthSession).where(AppAuthSession.user_id == user.id))
    database.add(
        AuditEvent(
            at=int(time()),
            actor=None,
            action=action,
            subject=user.username,
            outcome="success",
        )
    )


def change_access(
    database: Session, username: str, command: str, role: RoleName | None
) -> None:
    user = database.scalar(
        select(User).join(OidcAccount).where(User.username == username)
    )
    if not user or user.id == 1:
        raise ValueError("Only enrolled OIDC accounts can be changed this way.")
    if command == "role" and role is not None and role in ROLES:
        user.role = role
    elif command in ("disable", "enable"):
        user.disabled = command == "disable"
    else:
        raise ValueError("Invalid account operation.")
    revoke_and_audit(database, user, "account." + command)


def reset_local(database: Session, password: str) -> None:
    user = database.get(User, 1)
    if not user:
        raise ValueError("Initialize the local administrator first.")
    if not 12 <= len(password) <= 256:
        raise ValueError("Use a password with 12–256 characters.")
    user.password_hash = PASSWORD_HASHER.hash(password)
    revoke_and_audit(database, user, "account.reset_local")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="command", required=True)
    add = actions.add_parser("enroll")
    add.add_argument("username")
    add.add_argument("subject")
    add.add_argument("--role", choices=ROLES, required=True)
    role = actions.add_parser("role")
    role.add_argument("username")
    role.add_argument("role", choices=ROLES)
    for command in ("enable", "disable"):
        actions.add_parser(command).add_argument("username")
    actions.add_parser("reset-local")
    actions.add_parser("list")
    args = parser.parse_args()
    settings = Settings.from_env()
    engine = build_engine(settings.database_url)
    try:
        with Session(engine) as database:
            match args.command:
                case "enroll":
                    if not settings.oidc:
                        raise ValueError("Configure the OIDC issuer first.")
                    if database.get(User, 1) is None:
                        raise ValueError("Initialize the local administrator first.")
                    enroll(
                        database,
                        settings.oidc.issuer,
                        args.subject,
                        args.username,
                        args.role,
                    )
                case "reset-local":
                    password = getpass("New local administrator password: ")
                    if password != getpass("Repeat password: "):
                        raise ValueError("Passwords do not match.")
                    reset_local(database, password)
                case "list":
                    for item in database.scalars(select(User).order_by(User.username)):
                        print(
                            item.username,
                            item.role,
                            "disabled" if item.disabled else "enabled",
                        )
                    return
                case _:
                    change_access(
                        database,
                        args.username,
                        args.command,
                        getattr(args, "role", None),
                    )
            database.commit()
    except IntegrityError:
        parser.exit(1, "The username or OIDC subject is already enrolled.\n")
    except ValueError as error:
        parser.exit(1, f"{error}\n")
    finally:
        engine.dispose()
    print("Account access updated.")


if __name__ == "__main__":
    main()
