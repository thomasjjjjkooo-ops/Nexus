import os
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn
from alembic import command
from alembic.config import Config

with TemporaryDirectory(prefix="nexus-e2e-") as directory:
    database = (Path(directory) / "e2e.db").as_posix()
    os.environ["NEXUS_DATABASE_URL"] = f"sqlite:///{database}"
    command.upgrade(Config("alembic.ini"), "head")
    uvicorn.run(
        "nexus_server.main:app", host="127.0.0.1", port=18000, proxy_headers=False
    )
