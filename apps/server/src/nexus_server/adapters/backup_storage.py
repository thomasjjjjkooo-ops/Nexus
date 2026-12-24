"""Remote storage adapter for encrypted Nexus backup archives (WebDAV / OpenList / HTTP PUT)."""

from __future__ import annotations

import base64
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from pathlib import Path
from time import monotonic
from urllib.parse import unquote, urlsplit

from httpx2 import Client, HTTPError
from pydantic import BaseModel

from nexus_server.domain_types import RemoteStorageKind
from nexus_server.problem import ApiProblem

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


def _parse_propfind_files(data: bytearray) -> list[RemoteFileItem]:
    try:
        xml_text = data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ApiProblem(
            502, "backup_remote_invalid", "WebDAV listing is not valid UTF-8."
        ) from error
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
        try:
            parsed_path = unquote(urlsplit(href).path).rstrip("/")
        except ValueError as error:
            raise ApiProblem(
                502, "backup_remote_invalid", "WebDAV listing contains an invalid URL."
            ) from error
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

    def _request_status(
        self,
        method: str,
        url: str,
        headers: dict[str, str],
        content: str | Iterator[bytes] | None = None,
    ) -> int:
        try:
            with self.client.stream(
                method, url, headers=headers, content=content, follow_redirects=False
            ) as response:
                return response.status_code
        except HTTPError as error:
            raise ApiProblem(
                502,
                "backup_remote_unreachable",
                "Could not reach the remote backup storage target.",
            ) from error

    def _put_stream(
        self,
        upload_url: str,
        archive_path: Path,
        headers: dict[str, str],
    ) -> int:
        try:
            size = archive_path.stat().st_size
            return self._request_status(
                "PUT",
                upload_url,
                {**headers, "Content-Length": str(size)},
                _file_chunks(archive_path),
            )
        except OSError as error:
            raise ApiProblem(
                500, "backup_io_failed", "The local backup archive could not be read."
            ) from error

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

        status = self._put_stream(upload_url, archive_path, headers)
        if kind == "webdav" and status in (404, 409):
            if self._request_status("MKCOL", f"{target_base}/", auth_headers) in (
                200,
                201,
                204,
                405,
            ):
                status = self._put_stream(upload_url, archive_path, headers)

        if 300 <= status < 400:
            raise ApiProblem(
                502,
                "backup_remote_redirect",
                "Remote backup upload rejected an HTTP redirect.",
            )
        if status not in (200, 201, 204):
            raise ApiProblem(
                502,
                "backup_remote_rejected",
                f"Remote backup target rejected upload (HTTP {status}).",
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
        if kind == "webdav":
            status = self._request_status(
                "PROPFIND",
                f"{target_base}/",
                {
                    **headers,
                    "Depth": "0",
                    "Content-Type": "application/xml; charset=utf-8",
                },
                PROPFIND_BODY,
            )
        else:
            status = self._request_status("OPTIONS", f"{target_base}/", headers)

        elapsed_ms = int((monotonic() - started) * 1000)
        if 300 <= status < 400:
            return RemoteTestResult(
                ok=False,
                status_code=status,
                duration_ms=elapsed_ms,
                collection_exists=False,
                detail="Remote endpoint responded with an HTTP redirect (disallowed).",
            )
        if status in (200, 204, 207):
            return RemoteTestResult(
                ok=True,
                status_code=status,
                duration_ms=elapsed_ms,
                collection_exists=True,
                detail="Remote storage endpoint is reachable and authorized.",
            )
        if kind == "webdav" and status == 404:
            return RemoteTestResult(
                ok=True,
                status_code=status,
                duration_ms=elapsed_ms,
                collection_exists=False,
                detail="Server is reachable; directory does not exist yet and will be created via MKCOL on first upload.",
            )
        return RemoteTestResult(
            ok=False,
            status_code=status,
            duration_ms=elapsed_ms,
            collection_exists=False,
            detail=f"Remote endpoint returned HTTP {status}.",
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
            "Accept-Encoding": "identity",
        }
        try:
            with self.client.stream(
                "PROPFIND",
                f"{target_base}/",
                headers=headers,
                content=PROPFIND_BODY,
                follow_redirects=False,
            ) as res:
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
                data = bytearray()
                for chunk in res.iter_bytes():
                    if len(data) + len(chunk) > MAX_PROPFIND_BYTES:
                        raise ApiProblem(
                            502,
                            "backup_remote_invalid",
                            "Remote WebDAV listing response exceeded size limit.",
                        )
                    data.extend(chunk)
        except HTTPError as error:
            raise ApiProblem(
                502,
                "backup_remote_unreachable",
                "Could not reach the remote WebDAV storage target.",
            ) from error
        return _parse_propfind_files(data)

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
        status = self._request_status("DELETE", f"{target_base}/{filename}", headers)
        if 300 <= status < 400:
            raise ApiProblem(
                502,
                "backup_remote_redirect",
                "Remote backup delete rejected an HTTP redirect.",
            )
        if status not in (200, 202, 204, 404):
            raise ApiProblem(
                502,
                "backup_remote_rejected",
                f"Remote backup delete failed (HTTP {status}).",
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
        created = False
        completed = False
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
                with destination.open("xb") as handle:
                    created = True
                    for chunk in res.iter_bytes(STREAM_CHUNK_BYTES):
                        written += len(chunk)
                        if written > MAX_DOWNLOAD_BYTES:
                            raise ApiProblem(
                                502,
                                "backup_remote_too_large",
                                "Remote backup archive exceeded maximum download size.",
                            )
                        handle.write(chunk)
            completed = True
        except HTTPError as error:
            raise ApiProblem(
                502,
                "backup_remote_unreachable",
                "Could not reach the remote backup storage target.",
            ) from error
        except FileExistsError as error:
            raise ApiProblem(
                409,
                "backup_already_local",
                "A local backup with this filename already exists.",
            ) from error
        except OSError as error:
            raise ApiProblem(
                500,
                "backup_io_failed",
                "Could not write downloaded backup archive to disk.",
            ) from error
        finally:
            if created and not completed:
                destination.unlink(missing_ok=True)
        return written
