"""Create and restore authenticated, encrypted Nexus control-plane backups."""

import argparse
import base64
import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, time

from alembic.config import Config
from alembic.script import ScriptDirectory
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from sqlalchemy.engine import make_url

from nexus_server.config import Settings, secret

MAGIC = b"NEXUS-BACKUP\x01"
NONCE_SIZE = 12
TAG_SIZE = 16
CHUNK = 1024 * 1024
MAX_BYTES = 8 * 1024**3


def database_path(url: str) -> Path:
    database = make_url(url)
    if (
        database.get_backend_name() != "sqlite"
        or database.query
        or not database.database
        or database.database == ":memory:"
    ):
        raise ValueError("Backups require a file-backed Nexus SQLite database.")
    return Path(database.database).absolute()


def backup_key(value: str | None) -> bytes:
    try:
        key = base64.b64decode(value or "", altchars=b"-_", validate=True)
    except ValueError:
        key = b""
    if len(key) != 32:
        raise ValueError("Provide a distinct 32-byte base64url backup key.")
    return key


@contextmanager
def workspace(target: Path):
    target = target.absolute()
    if os.path.lexists(target):
        raise ValueError("The destination already exists. Choose a new path.")
    with TemporaryDirectory(prefix=".nexus-", dir=target.parent) as directory:
        yield Path(directory)


def install(staged: Path, target: Path) -> None:
    with staged.open("r+b") as file:
        os.fsync(file.fileno())
    # A hard link creates the destination atomically and can never replace it.
    os.link(staged, target)
    if os.name != "nt":
        directory = os.open(target.absolute().parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)


def check_database(path: Path, configurations: Config | None = None) -> str:
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as database:
        if database.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("The SQLite snapshot failed its integrity check.")
        if database.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise ValueError("The SQLite snapshot has invalid foreign keys.")
        versions = database.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchall()
        if len(versions) != 1:
            raise ValueError("The snapshot does not have one Nexus migration revision.")
        revision = versions[0][0]
        if not database.execute("SELECT name FROM roles LIMIT 1").fetchone():
            raise ValueError("The snapshot does not contain the Nexus roles.")
        if configurations:
            scripts = ScriptDirectory.from_config(configurations)
            if revision not in {step.revision for step in scripts.walk_revisions()}:
                raise ValueError(
                    "Use a Nexus version that supports the backup's database revision."
                )
        return revision


def encrypt(path: Path, archive: Path, key: bytes) -> None:
    size = path.stat().st_size
    if not 0 < size <= MAX_BYTES:
        raise ValueError("The database is empty or exceeds the supported backup size.")
    nonce = os.urandom(NONCE_SIZE)
    cipher = Cipher(algorithms.AES(key), modes.GCM(nonce)).encryptor()
    cipher.authenticate_additional_data(MAGIC)
    with path.open("rb") as source, archive.open("xb") as output:
        output.write(MAGIC + nonce)
        while data := source.read(CHUNK):
            output.write(cipher.update(data))
        output.write(cipher.finalize())
        output.write(cipher.tag)


def decrypt(archive: Path, path: Path, key: bytes) -> None:
    with archive.open("rb") as source:
        size = os.fstat(source.fileno()).st_size
        remaining = size - len(MAGIC) - NONCE_SIZE - TAG_SIZE
        if not 0 < remaining <= MAX_BYTES or source.read(len(MAGIC)) != MAGIC:
            raise ValueError("Invalid or oversized Nexus backup archive.")
        nonce = source.read(NONCE_SIZE)
        source.seek(-TAG_SIZE, os.SEEK_END)
        tag = source.read(TAG_SIZE)
        source.seek(len(MAGIC) + NONCE_SIZE)
        cipher = Cipher(algorithms.AES(key), modes.GCM(nonce, tag)).decryptor()
        cipher.authenticate_additional_data(MAGIC)
        with path.open("xb") as output:
            while remaining:
                data = source.read(min(CHUNK, remaining))
                if not data:
                    raise ValueError("Truncated backup archive.")
                output.write(cipher.update(data))
                remaining -= len(data)
            output.write(cipher.finalize())


def snapshot_directory(source: Path) -> TemporaryDirectory:
    # Keep plaintext SQLite work off the archive mount. Prefer the database
    # volume, since /tmp may be a small tmpfs in production containers.
    parent = source.absolute().parent
    return TemporaryDirectory(
        prefix=".nexus-snapshot-", dir=parent if os.access(parent, os.W_OK) else None
    )


def create(source: Path, target: Path, key: bytes) -> str:
    with workspace(target) as directory, snapshot_directory(source) as local:
        snapshot, archive = Path(local) / "snapshot.db", directory / "archive"
        with (
            closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as live,
            closing(sqlite3.connect(snapshot)) as copy,
        ):
            if (
                live.execute("PRAGMA page_count").fetchone()[0]
                * live.execute("PRAGMA page_size").fetchone()[0]
                > MAX_BYTES
            ):
                raise ValueError("The database exceeds the supported backup size.")
            deadline = monotonic() + 120

            def check_progress(_status, _remaining, _pages):
                if monotonic() > deadline:
                    raise ValueError(
                        "SQLite snapshot did not finish within two minutes."
                    )

            live.backup(copy, pages=256, progress=check_progress, sleep=0.05)
            copy.execute("PRAGMA journal_mode=DELETE")
        revision = check_database(snapshot)
        with closing(sqlite3.connect(snapshot)) as copy:
            network_table = copy.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='network_configurations'"
            ).fetchone()
            if (
                network_table
                and copy.execute(
                    "SELECT 1 FROM network_configurations WHERE pending"
                ).fetchone()
            ):
                raise ValueError(
                    "Finish the pending network rollback before taking a backup."
                )
        encrypt(snapshot, archive, key)
        archive.chmod(0o600)
        install(archive, target)
        return revision


def quarantine_restored_work(path: Path) -> None:
    # Keep uncertainty visible and require an operator to submit fresh requests.
    with closing(sqlite3.connect(path)) as database, database:
        tables = {
            name
            for (name,) in database.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        for query, table in (
            ("DELETE FROM app_auth_sessions", "app_auth_sessions"),
            ("DELETE FROM login_session_meta", "login_session_meta"),
            ("DELETE FROM login_sessions", "login_sessions"),
            ("DELETE FROM oidc_transactions", "oidc_transactions"),
            (
                "UPDATE users SET disabled=1 WHERE id IN (SELECT user_id FROM oidc_accounts)",
                "oidc_accounts",
            ),
            (
                "UPDATE ai_client_keys SET revoked_at=unixepoch() WHERE revoked_at IS NULL",
                "ai_client_keys",
            ),
            (
                "UPDATE mcp_clients SET revoked_at=unixepoch() WHERE revoked_at IS NULL",
                "mcp_clients",
            ),
            (
                "UPDATE node_invitations SET revoked_at=unixepoch() WHERE used_at IS NULL AND revoked_at IS NULL",
                "node_invitations",
            ),
            (
                "UPDATE remote_nodes SET last_seen=NULL,revoked_at=coalesce(revoked_at,unixepoch())",
                "remote_nodes",
            ),
            ("DELETE FROM node_nonces", "node_nonces"),
            (
                "UPDATE node_operations SET state='expired' WHERE state IN ('queued','dispatched')",
                "node_operations",
            ),
            (
                "UPDATE compute_jobs SET state='interrupted',message='restored_backup' WHERE state IN ('queued','reserved','running','canceling')",
                "compute_jobs",
            ),
            (
                "UPDATE comfy_runs SET state='failed',error='Interrupted by backup restoration.' WHERE state IN ('queued','submitting','submitted','running')",
                "comfy_runs",
            ),
            (
                "UPDATE lmstudio_downloads SET status='failed' WHERE status IN ('downloading','paused')",
                "lmstudio_downloads",
            ),
            (
                "UPDATE ollama_pulls SET status='failed',detail='Interrupted by backup restoration.' WHERE status='pulling'",
                "ollama_pulls",
            ),
            (
                "UPDATE deployment_operations SET state='failed',step='failed',error='Interrupted by backup restoration.' WHERE state IN ('queued','running')",
                "deployment_operations",
            ),
            (
                "UPDATE deployments SET state='failed' WHERE last_operation_id IN (SELECT id FROM deployment_operations WHERE state='failed' AND error='Interrupted by backup restoration.')",
                "deployments",
            ),
        ):
            if table in tables:
                database.execute(query)
        if "audit_events" in tables:
            database.execute(
                "INSERT INTO audit_events (at, action, outcome) VALUES (?, 'backup.restore', 'success')",
                (int(time()),),
            )


def restore(
    archive: Path,
    target: Path,
    key: bytes,
    *,
    config: Config,
    verify_only: bool = False,
) -> str:
    with workspace(target) as directory:
        snapshot = directory / "snapshot.db"
        decrypt(archive, snapshot, key)
        revision = check_database(snapshot, config)
        if not verify_only:
            quarantine_restored_work(snapshot)
            check_database(snapshot, config)
            snapshot.chmod(0o600)
            install(snapshot, target)
        return revision


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--alembic-config", type=Path, default=Path("alembic.ini"))
    actions = parser.add_subparsers(dest="command", required=True)
    for name in ("create", "verify", "restore"):
        subparser = actions.add_parser(name)
        subparser.add_argument("archive", type=Path)
        if name == "restore":
            subparser.add_argument("--destination", type=Path, required=True)
    args = parser.parse_args()
    try:
        settings = Settings.from_env()
        key = backup_key(secret("NEXUS_BACKUP_KEY"))
        if args.command == "create":
            revision = create(database_path(settings.database_url), args.archive, key)
        else:
            with TemporaryDirectory(prefix="nexus-verify-") as temporary:
                revision = restore(
                    args.archive,
                    args.destination
                    if args.command == "restore"
                    else Path(temporary) / "verified.db",
                    key,
                    config=Config(args.alembic_config),
                    verify_only=args.command == "verify",
                )
    except InvalidTag:
        parser.exit(1, "The backup key or archive authentication is invalid.\n")
    except (OSError, sqlite3.Error):
        parser.exit(
            1, "Backup operation failed. Check file access and database integrity.\n"
        )
    except ValueError as error:
        parser.exit(1, f"{error}\n")
    print(f"Backup {args.command} completed (database revision {revision}).")


if __name__ == "__main__":
    main()
