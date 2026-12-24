"""Native adapter for OpenList / AList management APIs and read-only browsing."""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from time import monotonic
from typing import Any, Literal
from urllib.parse import quote

from httpx2 import Client, HTTPError
from pydantic import BaseModel

from nexus_server.domain_types import OpenListAuthMode
from nexus_server.problem import ApiProblem

OpenListTaskKind = Literal["offline_download", "copy", "upload", "decompress"]
OPENLIST_TASK_KINDS: tuple[OpenListTaskKind, ...] = (
    "offline_download",
    "copy",
    "upload",
    "decompress",
)

SENSITIVE_KEY_RE = re.compile(
    r"(?i)(token|secret|password|passwd|cookie|key|credential|auth|cert)"
)


class OpenListStorageView(BaseModel):
    id: int
    mount_path: str
    driver: str
    status: str
    healthy: bool
    disabled: bool
    remark: str = ""
    modified: str | None = None
    order: int = 0


class OpenListTaskView(BaseModel):
    id: str
    kind: OpenListTaskKind
    name: str
    state: str
    status: str
    progress: float
    error: str = ""
    done: bool = False


class OpenListFileItem(BaseModel):
    name: str
    size: int
    is_dir: bool
    modified: str | None = None
    type: int = 0


def _redact(value: Any) -> Any:
    if isinstance(value, list):
        return [_redact(item) for item in value]
    if isinstance(value, dict):
        return {
            key: "[redacted]" if SENSITIVE_KEY_RE.search(key) else _redact(item)
            for key, item in value.items()
        }
    return value


def _redact_addition(raw_addition: Any) -> dict[str, Any]:
    try:
        if isinstance(raw_addition, str):
            raw_addition = json.loads(raw_addition)
        return _redact(raw_addition) if isinstance(raw_addition, dict) else {}
    except (ValueError, RecursionError):
        return {"_raw": "[redacted]"}


def _invalid_response() -> ApiProblem:
    return ApiProblem(
        502, "openlist_invalid_response", "OpenList returned an invalid response."
    )


def _integer(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise _invalid_response()
    try:
        return int(value)
    except ValueError as error:
        raise _invalid_response() from error


def _task_state_label(raw_state: Any, done: bool) -> str:
    if isinstance(raw_state, str) and raw_state.strip():
        return raw_state.strip()
    mapping = {
        0: "pending",
        1: "running",
        2: "succeeded",
        3: "canceling",
        4: "canceled",
        5: "errored",
        6: "failing",
        7: "failed",
        8: "waiting_retry",
        9: "before_retry",
    }
    if isinstance(raw_state, int) and raw_state in mapping:
        return mapping[raw_state]
    return "done" if done else "running"


class OpenListAdapter:
    def __init__(self, client: Client, allowed_targets: frozenset[str]) -> None:
        self.client = client
        self.allowed_targets = allowed_targets

    def check_target(self, url: str) -> str:
        normalized = url.rstrip("/")
        if normalized not in self.allowed_targets:
            raise ApiProblem(
                403,
                "openlist_target_not_allowed",
                "The OpenList URL is outside NEXUS_OPENLIST_TARGETS.",
            )
        return normalized

    def _request_json(
        self,
        method: str,
        url: str,
        *,
        token: str | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        headers: dict[str, str] = {"Accept": "application/json"}
        if token:
            if not token.isascii() or not token.isprintable() or token != token.strip():
                raise ApiProblem(
                    422, "openlist_invalid_token", "Invalid OpenList token."
                )
            headers["Authorization"] = token
        try:
            with self.client.stream(
                method, url, headers=headers, json=json_body, follow_redirects=False
            ) as response:
                status = response.status_code
                if 300 <= status < 400:
                    raise ApiProblem(
                        502, "openlist_redirect", "OpenList redirects are not allowed."
                    )
                if status in (401, 403):
                    raise ApiProblem(
                        502,
                        "openlist_auth_failed",
                        "OpenList rejected the configured credentials.",
                    )
                if status >= 400:
                    raise ApiProblem(
                        502,
                        "openlist_not_found" if status == 404 else "openlist_rejected",
                        f"OpenList returned HTTP {status}.",
                    )
                raw = bytearray()
                for chunk in response.iter_bytes():
                    if len(raw) + len(chunk) > 4 * 1024 * 1024:
                        raise _invalid_response()
                    raw.extend(chunk)
        except HTTPError as error:
            raise ApiProblem(
                502, "openlist_unreachable", "Could not reach the OpenList server."
            ) from error
        try:
            payload = json.loads(raw)
        except (ValueError, RecursionError) as error:
            raise _invalid_response() from error
        if not isinstance(payload, dict):
            raise _invalid_response()
        code = _integer(payload.get("code"))
        if code in (401, 403):
            raise ApiProblem(
                502,
                "openlist_auth_failed",
                "OpenList rejected the configured credentials.",
            )
        if code != 200:
            raise ApiProblem(
                502, "openlist_api_error", f"OpenList returned error code {code}."
            )
        return payload

    def resolve_token(
        self,
        *,
        base_url: str,
        auth_mode: OpenListAuthMode,
        username: str | None,
        secret_value: str | None,
    ) -> str:
        target = self.check_target(base_url)
        if not secret_value:
            raise ApiProblem(
                422,
                "openlist_credentials_missing",
                "Configure an OpenList API token or admin password first.",
            )
        if auth_mode == "token":
            return secret_value
        login_user = (username or "admin").strip() or "admin"
        payload = self._request_json(
            "POST",
            f"{target}/api/auth/login",
            json_body={"username": login_user, "password": secret_value},
        )
        data = payload.get("data")
        token = data.get("token") if isinstance(data, dict) else None
        if not isinstance(token, str) or not token:
            raise ApiProblem(
                502,
                "openlist_auth_failed",
                "OpenList login did not return a session token.",
            )
        return token

    def ping(self, base_url: str) -> tuple[bool, int]:
        target = self.check_target(base_url)
        started = monotonic()
        try:
            with self.client.stream(
                "GET", f"{target}/ping", follow_redirects=False
            ) as response:
                return response.status_code == 200, int((monotonic() - started) * 1000)
        except HTTPError as error:
            raise ApiProblem(
                502,
                "openlist_unreachable",
                "Could not reach the OpenList /ping endpoint.",
            ) from error

    def _storages(self, base_url: str, token: str) -> Iterator[dict[str, Any]]:
        target = self.check_target(base_url)
        seen: set[int] = set()
        # Bound pagination even if a server ignores page or reports an inconsistent total.
        for page in range(1, 51):
            payload = self._request_json(
                "GET",
                f"{target}/api/admin/storage/list?page={page}&per_page=200",
                token=token,
            )
            data = payload.get("data")
            if not isinstance(data, dict) or "content" not in data:
                raise _invalid_response()
            content = data["content"] if data["content"] is not None else []
            if not isinstance(content, list):
                raise _invalid_response()
            for item in content:
                if not isinstance(item, dict):
                    raise _invalid_response()
                identity = _integer(item.get("id"))
                if identity <= 0 or identity in seen:
                    raise _invalid_response()
                seen.add(identity)
                yield item
            if "total" not in data or len(seen) >= _integer(data["total"]):
                return
            if not content:
                raise _invalid_response()
        raise _invalid_response()

    def list_storages(self, base_url: str, token: str) -> list[OpenListStorageView]:
        result: list[OpenListStorageView] = []
        for item in self._storages(base_url, token):
            status_text = str(item.get("status") or "").strip()
            disabled = bool(item.get("disabled", False))
            healthy = (not disabled) and status_text.lower() == "work"
            result.append(
                OpenListStorageView(
                    id=_integer(item["id"]),
                    mount_path=str(item.get("mount_path") or "/"),
                    driver=str(item.get("driver") or "unknown"),
                    status=status_text or ("disabled" if disabled else "unknown"),
                    healthy=healthy,
                    disabled=disabled,
                    remark=str(item.get("remark") or ""),
                    modified=(
                        str(item["modified"])
                        if item.get("modified") is not None
                        else None
                    ),
                    order=_integer(item.get("order") or 0),
                )
            )
        return sorted(result, key=lambda row: (row.order, row.mount_path))

    def toggle_storage(
        self, base_url: str, token: str, storage_id: int, *, enable: bool
    ) -> None:
        target = self.check_target(base_url)
        action = "enable" if enable else "disable"
        self._request_json(
            "POST",
            f"{target}/api/admin/storage/{action}?id={int(storage_id)}",
            token=token,
        )

    def reload_storages(self, base_url: str, token: str) -> None:
        target = self.check_target(base_url)
        self._request_json(
            "POST",
            f"{target}/api/admin/storage/load_all",
            token=token,
        )

    def list_tasks(
        self, base_url: str, token: str, kind: OpenListTaskKind
    ) -> list[OpenListTaskView]:
        target = self.check_target(base_url)
        tasks: list[OpenListTaskView] = []
        for bucket, done in (("undone", False), ("done", True)):
            try:
                payload = self._request_json(
                    "GET",
                    f"{target}/api/admin/task/{kind}/{bucket}",
                    token=token,
                )
            except ApiProblem as problem:
                # Some AList/OpenList builds disable specific task endpoints (e.g. decompress)
                if problem.code == "openlist_not_found":
                    continue
                raise
            raw_list = payload.get("data")
            if not isinstance(raw_list, list):
                continue
            for item in raw_list:
                if not isinstance(item, dict):
                    continue
                try:
                    progress = float(item.get("progress") or 0.0)
                except (TypeError, ValueError):
                    progress = 0.0
                tasks.append(
                    OpenListTaskView(
                        id=str(item.get("id") or ""),
                        kind=kind,
                        name=str(item.get("name") or item.get("id") or "task"),
                        state=_task_state_label(item.get("state"), done),
                        status=str(item.get("status") or ""),
                        progress=max(0.0, min(100.0, progress)),
                        error=str(item.get("error") or ""),
                        done=done,
                    )
                )
        return tasks

    def task_action(
        self,
        base_url: str,
        token: str,
        kind: OpenListTaskKind,
        action: Literal["retry", "cancel", "delete"],
        task_id: str,
    ) -> None:
        target = self.check_target(base_url)
        encoded = quote(task_id, safe="")
        self._request_json(
            "POST",
            f"{target}/api/admin/task/{kind}/{action}?tid={encoded}",
            token=token,
        )

    def clear_done_tasks(
        self, base_url: str, token: str, kind: OpenListTaskKind
    ) -> None:
        target = self.check_target(base_url)
        self._request_json(
            "POST",
            f"{target}/api/admin/task/{kind}/clear_done",
            token=token,
        )

    def list_files(
        self,
        base_url: str,
        token: str,
        path: str = "/",
        *,
        page: int = 1,
        per_page: int = 100,
    ) -> list[OpenListFileItem]:
        target = self.check_target(base_url)
        clean_path = "/" + path.lstrip("/") if path else "/"
        if ".." in clean_path.split("/"):
            raise ApiProblem(
                400, "invalid_path", "Directory path must not contain '..'."
            )
        payload = self._request_json(
            "POST",
            f"{target}/api/fs/list",
            token=token,
            json_body={
                "path": clean_path,
                "password": "",
                "page": page,
                "per_page": per_page,
                "refresh": False,
            },
        )
        data = payload.get("data") or {}
        content = data.get("content") if isinstance(data, dict) else []
        if not isinstance(content, list):
            return []
        items: list[OpenListFileItem] = []
        for entry in content:
            if not isinstance(entry, dict):
                continue
            items.append(
                OpenListFileItem(
                    name=str(entry.get("name") or ""),
                    size=_integer(entry.get("size") or 0),
                    is_dir=bool(entry.get("is_dir", False)),
                    modified=(
                        str(entry["modified"])
                        if entry.get("modified") is not None
                        else None
                    ),
                    type=_integer(entry.get("type") or 0),
                )
            )
        return sorted(items, key=lambda item: (not item.is_dir, item.name.casefold()))

    def export_sanitized_config(self, base_url: str, token: str) -> dict[str, Any]:
        target = self.check_target(base_url)
        sanitized_storages = []
        for item in self._storages(target, token):
            sanitized_storages.append(
                {
                    "id": item.get("id"),
                    "mount_path": item.get("mount_path"),
                    "driver": item.get("driver"),
                    "disabled": bool(item.get("disabled", False)),
                    "order": item.get("order", 0),
                    "remark": item.get("remark", ""),
                    "status": item.get("status", ""),
                    "addition_redacted": _redact_addition(item.get("addition")),
                }
            )
        public_settings: dict[str, Any] = {}
        try:
            settings_payload = self._request_json(
                "GET", f"{target}/api/public/settings", token=token
            )
            data = settings_payload.get("data")
            if isinstance(data, dict):
                public_settings = _redact(data)
        except ApiProblem:
            public_settings = {}
        return {
            "base_url": target,
            "storages": sanitized_storages,
            "public_settings": public_settings,
        }
