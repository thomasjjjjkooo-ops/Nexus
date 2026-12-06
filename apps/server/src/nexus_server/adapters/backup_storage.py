"""Remote storage adapter for encrypted Nexus backup archives (WebDAV / OpenList / HTTP PUT)."""

from __future__ import annotations

import base64
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from pathlib import Path
from time import monotonic
from typing import Literal
from urllib.parse import unquote, urlsplit

from httpx2 import Client, HTTPError
from pydantic import BaseModel

from nexus_server.problem import ApiProblem

RemoteStorageKind = Literal["webdav", "http_put"]
STREAM_CHUNK_BYTES = 64 * 1024
MAX_PROPFIND_BYTES = 2 * 1024 * 1024
MAX_DOWNLOAD_BYTES = 512 * 1024 * 1024
SAFE_ARCHIVE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{4,199}\.nxsbak$")
PROPFIND_BODY = (
    '<?xml version="1.0" encoding="utf-8"?>'
    '<D:propfind xmlns:D="DAV:">'
    "<D:prop><D:getcontentlength/><D:getlastmodified/><D:resourcetype/></D:prop>"
    "</D:propfind>"
)


class RemoteFileItem(BaseModel):
    filename: str
    size_bytes: int | None = None
    last_modified: str | None = None


class RemoteTestResult(BaseModel):
    ok: bool
    status_code: int
    duration_ms: int
    collection_exists: bool
    detail: str


def _file_chunks(path: Path, chunk_size: int = STREAM_CHUNK_BYTES) -> Iterator[bytes]:
    with path.open("rb") as handle:
        while chunk := handle.read(chunk_size):
            yield chunk


def _local_tag(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[1].lower()
    return tag.lower()


def _parse_propfind_files(xml_text: str) -> list[RemoteFileItem]:
    if len(xml_text.encode("utf-8")) > MAX_PROPFIND_BYTES:
        raise ApiProblem(
            502,
            "backup_remote_invalid",
            "Remote WebDAV listing response exceeded size limit.",
        )
    if "<!DOCTYPE" in xml_text.upper() or "<!ENTITY" in xml_text.upper():
        raise ApiProblem(
            502,
            "backup_remote_invalid",
            "Remote WebDAV listing contained disallowed XML declarations.",
        )
    try:
        root = ET.fromstring(xml_text)  # noqa: S314 - DTD/ENTITY explicitly rejected above
    except ET.ParseError as error:
        raise ApiProblem(
            502,
            "backup_remote_invalid",
            "Remote WebDAV listing returned malformed XML.",
        ) from error

    items: dict[str, RemoteFileItem] = {}
    for element in root.iter():
        if _local_tag(element.tag) != "response":
            continue
        href = ""
        size_bytes: int | None = None
        last_modified: str | None = None
        is_collection = False
        for child in element.iter():
            name = _local_tag(child.tag)
            if name == "href" and child.text and not href:
                href = child.text.strip()
            elif name == "collection":
                is_collection = True
            elif name == "getcontentlength" and child.text:
                try:
                    size_bytes = int(child.text.strip())
                except ValueError:
                    size_bytes = None
            elif name == "getlastmodified" and child.text:
                last_modified = child.text.strip()
        if is_collection or not href:
            continue
        parsed_path = unquote(urlsplit(href).path).rstrip("/")
        filename = parsed_path.rsplit("/", 1)[-1] if "/" in parsed_path else parsed_path
        if not SAFE_ARCHIVE_RE.fullmatch(filename):
            continue
        items[filename] = RemoteFileItem(
            filename=filename,
            size_bytes=size_bytes,
            last_modified=last_modified,
        )
    return sorted(items.values(), key=lambda item: item.filename, reverse=True)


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

    @staticmethod
    def _validate_filename(filename: str) -> None:
        if (
            "/" in filename
            or "\\" in filename
            or ".." in filename
            or not SAFE_ARCHIVE_RE.fullmatch(filename)
        ):
            raise ApiProblem(
                400, "backup_invalid_name", "Invalid backup archive filename."
            )

    @staticmethod
    def _auth_headers(
        kind: RemoteStorageKind,
        username: str | None = None,
        secret_value: str | None = None,
    ) -> dict[str, str]:
        headers: dict[str, str] = {}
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
        return headers

    def _put_stream(
        self,
        upload_url: str,
        archive_path: Path,
        headers: dict[str, str],
    ):
        try:
            size = archive_path.stat().st_size
        except OSError as error:
            raise ApiProblem(
                500, "backup_io_failed", "The local backup archive could not be read."
            ) from error
        req_headers = {**headers, "Content-Length": str(size)}
        try:
            return self.client.put(
                upload_url,
                content=_file_chunks(archive_path),
                headers=req_headers,
                follow_redirects=False,
            )
        except OSError as error:
            raise ApiProblem(
                500, "backup_io_failed", "The local backup archive could not be read."
            ) from error
        except HTTPError as error:
            raise ApiProblem(
                502,
                "backup_remote_unreachable",
                "Could not reach the remote backup storage target.",
            ) from error

    def _ensure_webdav_collection(
        self,
        target_base: str,
        auth_headers: dict[str, str],
    ) -> bool:
        try:
            res = self.client.request(
                "MKCOL",
                f"{target_base}/",
                headers=auth_headers,
                follow_redirects=False,
            )
        except HTTPError:
            return False
        return res.status_code in (200, 201, 204, 405)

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
        self._validate_filename(filename)
        upload_url = f"{target_base}/{filename}"
        auth_headers = self._auth_headers(kind, username, secret_value)
        headers: dict[str, str] = {
            "Content-Type": "application/octet-stream",
            "X-Nexus-Backup-Archive": filename,
            **auth_headers,
        }

        response = self._put_stream(upload_url, archive_path, headers)
        if kind == "webdav" and response.status_code in (404, 409):
            if self._ensure_webdav_collection(target_base, auth_headers):
                response = self._put_stream(upload_url, archive_path, headers)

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

    def test_connection(
        self,
        *,
        kind: RemoteStorageKind,
        base_url: str,
        username: str | None = None,
        secret_value: str | None = None,
    ) -> RemoteTestResult:
        target_base = self.check_target(base_url)
        headers = self._auth_headers(kind, username, secret_value)
        started = monotonic()
        try:
            if kind == "webdav":
                res = self.client.request(
                    "PROPFIND",
                    f"{target_base}/",
                    headers={
                        **headers,
                        "Depth": "0",
                        "Content-Type": "application/xml; charset=utf-8",
                    },
                    content=PROPFIND_BODY,
                    follow_redirects=False,
                )
            else:
                res = self.client.request(
                    "OPTIONS",
                    f"{target_base}/",
                    headers=headers,
                    follow_redirects=False,
                )
        except HTTPError as error:
            raise ApiProblem(
                502,
                "backup_remote_unreachable",
                "Could not reach the remote backup storage target.",
            ) from error

        elapsed_ms = int((monotonic() - started) * 1000)
        if 300 <= res.status_code < 400:
            return RemoteTestResult(
                ok=False,
                status_code=res.status_code,
                duration_ms=elapsed_ms,
                collection_exists=False,
                detail="Remote endpoint responded with an HTTP redirect (disallowed).",
            )
        if res.status_code in (200, 204, 207):
            return RemoteTestResult(
                ok=True,
                status_code=res.status_code,
                duration_ms=elapsed_ms,
                collection_exists=True,
                detail="Remote storage endpoint is reachable and authorized.",
            )
        if kind == "webdav" and res.status_code == 404:
            return RemoteTestResult(
                ok=True,
                status_code=res.status_code,
                duration_ms=elapsed_ms,
                collection_exists=False,
                detail="Server is reachable; directory does not exist yet and will be created via MKCOL on first upload.",
            )
        return RemoteTestResult(
            ok=False,
            status_code=res.status_code,
            duration_ms=elapsed_ms,
            collection_exists=False,
            detail=f"Remote endpoint returned HTTP {res.status_code}.",
        )

    def list_remote(
        self,
        *,
        kind: RemoteStorageKind,
        base_url: str,
        username: str | None = None,
        secret_value: str | None = None,
    ) -> list[RemoteFileItem]:
        if kind != "webdav":
            raise ApiProblem(
                422,
                "backup_remote_unsupported",
                "Remote archive listing is only supported for WebDAV / OpenList targets.",
            )
        target_base = self.check_target(base_url)
        headers = {
            **self._auth_headers(kind, username, secret_value),
            "Depth": "1",
            "Content-Type": "application/xml; charset=utf-8",
        }
        try:
            res = self.client.request(
                "PROPFIND",
                f"{target_base}/",
                headers=headers,
                content=PROPFIND_BODY,
                follow_redirects=False,
            )
        except HTTPError as error:
            raise ApiProblem(
                502,
                "backup_remote_unreachable",
                "Could not reach the remote WebDAV storage target.",
            ) from error
        if res.status_code == 404:
            return []
        if 300 <= res.status_code < 400:
            raise ApiProblem(
                502,
                "backup_remote_redirect",
                "Remote WebDAV listing rejected an HTTP redirect.",
            )
        if res.status_code not in (200, 207):
            raise ApiProblem(
                502,
                "backup_remote_rejected",
                f"Remote WebDAV listing failed (HTTP {res.status_code}).",
            )
        return _parse_propfind_files(res.text)

    def delete_remote(
        self,
        *,
        kind: RemoteStorageKind,
        base_url: str,
        filename: str,
        username: str | None = None,
        secret_value: str | None = None,
    ) -> None:
        target_base = self.check_target(base_url)
        self._validate_filename(filename)
        headers = self._auth_headers(kind, username, secret_value)
        try:
            res = self.client.delete(
                f"{target_base}/{filename}",
                headers=headers,
                follow_redirects=False,
            )
        except HTTPError as error:
            raise ApiProblem(
                502,
                "backup_remote_unreachable",
                "Could not reach the remote backup storage target.",
            ) from error
        if 300 <= res.status_code < 400:
            raise ApiProblem(
                502,
                "backup_remote_redirect",
                "Remote backup delete rejected an HTTP redirect.",
            )
        if res.status_code not in (200, 202, 204, 404):
            raise ApiProblem(
                502,
                "backup_remote_rejected",
                f"Remote backup delete failed (HTTP {res.status_code}).",
            )

    def download_remote(
        self,
        *,
        kind: RemoteStorageKind,
        base_url: str,
        filename: str,
        destination: Path,
        username: str | None = None,
        secret_value: str | None = None,
    ) -> int:
        target_base = self.check_target(base_url)
        self._validate_filename(filename)
        headers = self._auth_headers(kind, username, secret_value)
        written = 0
        try:
            with self.client.stream(
                "GET",
                f"{target_base}/{filename}",
                headers=headers,
                follow_redirects=False,
            ) as res:
                if 300 <= res.status_code < 400:
                    raise ApiProblem(
                        502,
                        "backup_remote_redirect",
                        "Remote backup download rejected an HTTP redirect.",
                    )
                if res.status_code != 200:
                    raise ApiProblem(
                        502,
                        "backup_remote_rejected",
                        f"Remote backup download failed (HTTP {res.status_code}).",
                    )
                with destination.open("wb") as handle:
                    for chunk in res.iter_bytes(STREAM_CHUNK_BYTES):
                        written += len(chunk)
                        if written > MAX_DOWNLOAD_BYTES:
                            raise ApiProblem(
                                502,
                                "backup_remote_too_large",
                                "Remote backup archive exceeded maximum download size.",
                            )
                        handle.write(chunk)
        except HTTPError as error:
            destination.unlink(missing_ok=True)
            raise ApiProblem(
                502,
                "backup_remote_unreachable",
                "Could not reach the remote backup storage target.",
            ) from error
        except ApiProblem:
            destination.unlink(missing_ok=True)
            raise
        except OSError as error:
            destination.unlink(missing_ok=True)
            raise ApiProblem(
                500,
                "backup_io_failed",
                "Could not write downloaded backup archive to disk.",
            ) from error
        return written
