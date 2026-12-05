import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

import uvicorn
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet

from nexus_server.admin import create_admin
from nexus_server.db import build_engine


class HealthFixture(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self.send_response(200 if self.path == "/ready" else 503)
        self.end_headers()

    def log_message(self, _format, *_args) -> None:
        pass


with TemporaryDirectory(prefix="nexus-e2e-") as directory:
    database = (Path(directory) / "e2e.db").as_posix()
    os.environ["NEXUS_DATABASE_URL"] = f"sqlite:///{database}"
    os.environ["NEXUS_AI_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
    os.environ["NEXUS_HEALTH_TARGETS"] = (
        "http://127.0.0.1:18001/ready,http://127.0.0.1:18001/down"
    )
    command.upgrade(Config("alembic.ini"), "head")
    engine = build_engine(os.environ["NEXUS_DATABASE_URL"])
    try:
        create_admin(engine, "nexus-e2e", "browser-fixture-password")
    finally:
        engine.dispose()
    with ThreadingHTTPServer(("127.0.0.1", 18001), HealthFixture) as fixture:
        thread = Thread(target=fixture.serve_forever, daemon=True)
        thread.start()
        try:
            uvicorn.run(
                "nexus_server.main:app",
                host="127.0.0.1",
                port=18000,
                proxy_headers=False,
            )
        finally:
            fixture.shutdown()
            thread.join()
