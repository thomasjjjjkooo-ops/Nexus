"""Remote upload adapter for encrypted Nexus backup archives (WebDAV / OpenList / HTTP PUT)."""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Literal

from httpx2 import Client, HTTPError

from nexus_server.problem import ApiProblem

RemoteStorageKind = Literal["webdav", "http_put"]


class BackupStorageAdapter:
    def __init__(self, client: Client, allowed_targets: frozenset[str]) -> None:
        self.client = client
        self.allowed_targets = allowed_targets

    def check_target(self, url: str) -> str:
        normalized = url.rstrip("/")
        if normalized not in self.allowed_targets:
            raise ApiProblem(
                403,
                "backup_target_not_allowed",
                "The remote backup URL is outside NEXUS_BACKUP_TARGETS.",
            )
        return normalized

    def upload(
        self,
        *,
        kind: RemoteStorageKind,
        base_url: str,
        filename: str,
        archive_path: Path,
        username: str | None = None,
        secret_value: str | None = None,
    ) -> None:
        target_base = self.check_target(base_url)
        if "/" in filename or "\\" in filename or ".." in filename:
            raise ApiProblem(
                400, "backup_invalid_name", "Invalid backup archive filename."
            )
        upload_url = f"{target_base}/{filename}"
        headers: dict[str, str] = {
            "Content-Type": "application/octet-stream",
            "X-Nexus-Backup-Archive": filename,
        }
        if kind == "webdav":
            if username is not None and secret_value is not None:
                token = base64.b64encode(f"{username}:{secret_value}".encode()).decode(
                    "ascii"
                )
                headers["Authorization"] = f"Basic {token}"
            elif secret_value:
                headers["Authorization"] = f"Bearer {secret_value}"
        elif kind == "http_put" and secret_value:
            headers["Authorization"] = f"Bearer {secret_value}"

        try:
            data = archive_path.read_bytes()
        except OSError as error:
            raise ApiProblem(
                500, "backup_io_failed", "The local backup archive could not be read."
            ) from error

        try:
            response = self.client.put(
                upload_url,
                content=data,
                headers=headers,
                follow_redirects=False,
            )
        except HTTPError as error:
            raise ApiProblem(
                502,
                "backup_remote_unreachable",
                "Could not reach the remote backup storage target.",
            ) from error

        if 300 <= response.status_code < 400:
            raise ApiProblem(
                502,
                "backup_remote_redirect",
                "Remote backup upload rejected an HTTP redirect.",
            )
        if response.status_code not in (200, 201, 204):
            raise ApiProblem(
                502,
                "backup_remote_rejected",
                f"Remote backup target rejected upload (HTTP {response.status_code}).",
            )
