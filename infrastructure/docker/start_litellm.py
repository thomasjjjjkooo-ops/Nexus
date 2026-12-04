"""Inject Compose secret files into the LiteLLM process environment."""

import os
import sys
from pathlib import Path
from urllib.parse import quote


def read(name):
    value = (Path("/run/secrets") / name).read_text().rstrip("\r\n")
    if not value or len(value) > 4096:
        raise SystemExit("A LiteLLM secret is empty or too large.")
    return value


os.environ["LITELLM_MASTER_KEY"] = read("litellm-key")
os.environ["LITELLM_SALT_KEY"] = read("litellm-salt")
password = quote(read("litellm-db-password"), safe="")
os.environ["DATABASE_URL"] = f"postgresql://litellm:{password}@litellm-db:5432/litellm"
os.execv("/app/docker-entrypoint.sh", ["/app/docker-entrypoint.sh", *sys.argv[1:]])  # noqa: S606 - fixed upstream executable
